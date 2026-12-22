#!/usr/bin/env python3
"""The register-cluster wizard, over the chart's OWN jq and widgets.

Registering a cluster is a Form that POSTs a KubernetesTarget as the caller (/call), under a Steps that reads the
Form's review state (Connect, Review, Verify). This renders helm/clusters-page and runs the real programs (the
RESTAction cluster-register-formdef's steps and filter, every widgetDataTemplate, the submit's payloadToOverride and
its navigation) rather than keeping copies here.

WHAT IT PINS, because each is a way registration could silently go wrong:
  - THE NAMESPACE IS ONE VALUE. The form used to send a body with metadata.namespace = the chart's PAGE namespace
    (krateo-clusters) while its POST ref named the RELEASE namespace (krateo-system). The frontend addresses the
    write by the BODY's namespace, so the target landed where no blueprint can resolve it (core-provider resolves a
    CompositionDefinition's targetRef in the definition's own namespace). Now the body's namespace is the form's
    namespace field, whatever it is, and the navigation after the write uses the same two values.
  - THE NAMESPACE CHOICES are the namespaces where the caller may create kubernetestargets (the authorizer's
    answer, not a list this chart makes), defaulting to the one that holds the most blueprints; a caller who may
    create in none, or whose namespaces could not be read, gets no namespace, a warning, and a Form that cannot be
    submitted. A namespace is guessed from neither.
  - `hub` CANNOT BE REGISTERED: Deploy to clusters names its hub definition <prefix>-hub, so a cluster called hub
    would collide with it. The field's pattern refuses exactly `hub` and nothing that merely contains it.
  - THE SECRET IS TYPED, NEVER READ: name, namespace and key are three required fields; no RESTAction of the chart
    reads a Secret; the one write is a POST of kubernetestargets; no kubeconfig text is taken.
  - THE NOTICES say what the person needs before registering (Kubernetes 1.36, the API reachable from this
    platform, the credential's RBAC, a registry the cluster can reach), the Secret's two accepted shapes, and the
    reserved name.
  - THE WIZARD: three steps, the Form reviews before it writes, and the page is header, steps, form.

WHAT THIS CANNOT TEST: the userAccessFilter itself (snowplow's refilter against a live apiserver) and the
frontend's address-by-body rewrite. It covers the chart's half: what the form sends and what it offers.

With --crds DIR or --floor, every widget resolved here is validated against its CRD.
Usage: test-cluster-register.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')
CHART_DIR = os.environ.get('CLUSTERS_CHART') or os.path.join(REPO, 'helm', 'clusters-page')

FORBIDDEN = {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'code': 403, 'reason': 'Forbidden',
             'message': 'namespaces is forbidden: User "erin" cannot list resource "namespaces" at the cluster scope'}


class Err:
    def __init__(self, value):
        self.value = value


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def expr(s):
    s = (s or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


def ns_items(*names):
    return [{'metadata': {'name': n}} for n in names]


def cd_items(*namespaces):
    return [{'metadata': {'name': f'bp{i}', 'namespace': n}} for i, n in enumerate(namespaces)]


def formdef(chart, namespaces, compdefs=()):
    """snowplow's resolution of RESTAction cluster-register-formdef: each step's response under its name through
    the step's own filter (the userAccessFilter has already dropped what the caller may not create), a failed
    continueOnError step leaving only its errorKey list."""
    ra = chart.get('RESTAction', 'cluster-register-formdef')
    data = {}
    for step in ra['spec']['api']:
        name = step['name']
        raw = namespaces if name == 'namespaces' else compdefs
        raw = raw if isinstance(raw, Err) else list(raw)
        if isinstance(raw, Err):
            assert step.get('continueOnError'), f'{name} fails without continueOnError'
            data.setdefault(step.get('errorKey', 'error'), []).append(raw.value)
            continue
        items = raw
        data[name] = tbi.jq(step['filter'], {name: {'items': items}}) if step.get('filter') else items
    return tbi.jq(ra['spec']['filter'], data), ra


def form(chart, out, label):
    return tbi.resolved_widget(chart, 'Form', 'register-cluster', out, {}, label)['spec']['widgetData']


def body_and_route(chart, values):
    """What the submit sends and where it navigates, for these form values: the static payload with every
    payloadToOverride applied over {json: values} (the only context the override jq sees), then the success route
    over {json: body}."""
    act = chart.get('Form', 'register-cluster')['spec']['widgetData']['actions']['rest'][0]
    body = copy.deepcopy(act.get('payload') or {})
    for o in act.get('payloadToOverride') or []:
        tbi.set_path(body, o['name'], tbi.jq(expr(o['value']), {'json': values}))
    route = tbi.jq(expr(act['onSuccessNavigateTo']), {'json': body}) if expr(act.get('onSuccessNavigateTo')) else act.get('onSuccessNavigateTo')
    return body, route


def create_ref(chart, out):
    entries = [e['template'] for e in chart.get('Form', 'register-cluster')['spec'].get('resourcesRefsTemplate') or []]
    assert len(entries) == 1, f'expected one ref template, got {len(entries)}'
    return {k: (tbi.jq(expr(v), out) if isinstance(v, str) and expr(v) else v) for k, v in entries[0].items()}


def check_the_body_names_the_namespace_the_person_chose(chart):
    """The control for the bug: whatever namespace the form holds is the body's metadata.namespace, and the
    route after the write names the same namespace and name. A body with a constant namespace (the page's, or the
    release's) fails here for every choice but one."""
    f = []
    for ns in ('krateo-system', 'team-payments', 'cluster-registry'):
        values = {'name': 'prod-eu', 'namespace': ns, 'secretName': 'prod-eu-kubeconfig', 'secretNamespace': ns, 'secretKey': 'kubeconfig'}
        body, route = body_and_route(chart, values)
        expect(f, f'{ns}: the body names that namespace', body.get('metadata', {}).get('namespace'), ns)
        expect(f, f'{ns}: and the cluster\'s name', body.get('metadata', {}).get('name'), 'prod-eu')
        expect(f, f'{ns}: the route is the cluster\'s page in that namespace', route, f'/clusters/{ns}/prod-eu')
        expect(f, f'{ns}: the body is a KubernetesTarget referencing the typed Secret',
               (body.get('apiVersion'), body.get('kind'), body.get('spec')),
               ('core.krateo.io/v1alpha1', 'KubernetesTarget',
                {'kubeconfigRef': {'name': 'prod-eu-kubeconfig', 'namespace': ns, 'key': 'kubeconfig'}}))
    return f


def check_the_post_ref_and_the_body_agree(chart):
    """The POST ref's namespace is the form's default, a namespace the caller may create in (else snowplow drops
    the ref and the button sends nothing); the body's namespace is the form's namespace field, whose default is
    the same value. So with the default left alone they are one namespace, and a pick moves only the body, which
    the frontend uses to address the write."""
    f = []
    out, _ = formdef(chart, ns_items('krateo-system', 'team-payments'), cd_items('krateo-system', 'krateo-system', 'team-payments'))
    w = form(chart, out, 'register (default)')
    ref = create_ref(chart, out)
    expect(f, 'the ref is a POST of kubernetestargets', {k: ref.get(k) for k in ('id', 'apiVersion', 'resource', 'verb')},
           {'id': 'create-target', 'apiVersion': 'core.krateo.io/v1alpha1', 'resource': 'kubernetestargets', 'verb': 'POST'})
    expect(f, 'the ref\'s namespace is the default the form opens on', (ref.get('namespace'), w['initialValues']['namespace']),
           ('krateo-system', 'krateo-system'))
    expect(f, 'it is one the caller may create in', ref.get('namespace') in out['namespaces'], True)
    body, _ = body_and_route(chart, dict(w['initialValues'], name='x', secretName='s'))
    expect(f, 'left alone, the body lands where the ref points', body['metadata']['namespace'], ref.get('namespace'))
    act = chart.get('Form', 'register-cluster')['spec']['widgetData']['actions']['rest'][0]
    expect(f, 'the static payload carries no namespace of its own (neither the page\'s nor the release\'s)',
           'namespace' in (act.get('payload') or {}).get('metadata', {}), False)
    return f


def check_the_namespace_choices_are_where_the_caller_may_create(chart):
    f = []
    # Default: the release namespace when the caller may create there (Deploy to clusters creates its definitions
    # in it, and a cluster is usable only by blueprints in its own namespace), whatever holds more blueprints.
    rel = tbi.NS
    out, _ = formdef(chart, ns_items('team-b', rel), cd_items('team-b', 'team-b', rel))
    expect(f, 'the release namespace wins when allowed', out['default'], rel)
    w = form(chart, out, 'register (release default)')
    expect(f, 'the field says which namespace blueprints can use, and that Deploy to clusters uses the release one',
           [(h['name'], h['text'], h['textKey'], h['textParams']) for h in w['fieldHelp']],
           [('namespace', f'Blueprints can deploy only to clusters in their own namespace. Deploy to clusters uses {rel}.',
             'app.clusters.register-fields.namespace-description', {'namespace': rel})])
    # Not allowed there: the namespace with the most blueprints among those the caller may create in; ties by name.
    out, _ = formdef(chart, ns_items('team-a', 'other', 'team-b'), cd_items('other', 'team-b', 'team-b', 'elsewhere', 'elsewhere', 'elsewhere'))
    expect(f, 'choices are exactly the namespaces the authorizer allowed', out['namespaces'], ['team-a', 'other', 'team-b'])
    expect(f, 'the default is the busiest of those (blueprints in a namespace the caller may not use do not count)', out['default'], 'team-b')
    expect(f, 'it can be submitted', out['blocked'], False)
    w = form(chart, out, 'register (a tenant)')
    expect(f, 'the Select offers them', w['schema']['properties']['namespace']['enum'], ['team-a', 'other', 'team-b'])
    expect(f, 'it opens on the default, the Secret\'s namespace following it, the key conventional',
           w['initialValues'], {'namespace': 'team-b', 'secretNamespace': 'team-b', 'secretKey': 'kubeconfig'})
    expect(f, 'submit is enabled', w['submitDisabled'], False)
    out, _ = formdef(chart, ns_items('b', 'a'), cd_items('a', 'b'))
    expect(f, 'a tie goes to the name', out['default'], 'a')
    out, _ = formdef(chart, ns_items('only-here'), [])
    expect(f, 'no blueprint anywhere: the first namespace allowed', out['default'], 'only-here')
    # Nowhere to create: no namespace, a warning first, no submit.
    out, _ = formdef(chart, [], cd_items('krateo-system'))
    w = form(chart, out, 'register (may create nowhere)')
    expect(f, 'may create nowhere: nothing is guessed', (out['namespaces'], out['default'], out['blocked']), ([], '', True))
    expect(f, 'it cannot be submitted', w['submitDisabled'], True)
    expect(f, 'the first notice is a warning that says so', (w['notices'][0]['type'], w['notices'][0]['title']),
           ('warning', 'You may not register a cluster in any namespace'))
    expect(f, 'and the Select is empty', w['schema']['properties']['namespace']['enum'], [])
    # Could not read: not the same as "nowhere", and said as such.
    out, _ = formdef(chart, Err(FORBIDDEN), cd_items('krateo-system'))
    w = form(chart, out, 'register (namespaces unreadable)')
    expect(f, 'unreadable: blocked, nothing guessed', (out['namespaces'], out['default'], out['blocked']), ([], '', True))
    expect(f, 'it says the read failed (not that the caller may create nowhere), with the class of the error',
           (w['notices'][0]['type'], w['notices'][0]['title'], 'access was denied' in ' '.join(x['text'] for x in w['notices'][0]['paragraphs'])),
           ('warning', 'The namespaces you may register clusters in could not be read', True))
    # The blueprints read failing costs only the default.
    out, _ = formdef(chart, ns_items('a', 'b'), Err(FORBIDDEN))
    expect(f, 'blueprints unreadable: still submittable, first namespace', (out['default'], out['blocked']), ('a', False))
    return f


def check_hub_cannot_be_registered(chart):
    """The reserved name. The pattern is the field's own rule, run by the form before anything is sent."""
    f = []
    # The rule is static (the field's pattern), so it is read from the Form as authored, before any RESTAction.
    prop = chart.get('Form', 'register-cluster')['spec']['widgetData']['schema']['properties']['name']
    pattern = prop.get('pattern')
    if not pattern:
        return ['the cluster name has no pattern: `hub` would be accepted']
    rx = re.compile(pattern)
    for name, ok in [('hub', False), ('prod-eu', True), ('hub-eu', True), ('eu-hub', True), ('hubs', True), ('myhub', True), ('Hub', False),
                     ('HUB', False), ('-hub', False), ('hub-', False), ('prod_eu', False), ('a', True), ('0', True), ('', False)]:
        expect(f, f'name {name!r} is {"accepted" if ok else "refused"}', rx.search(name) is not None, ok)
    expect(f, 'the field says so', 'hub' in prop['description'] and 'reserved' in prop['description'], True)
    expect(f, 'and says why: it stands for this platform when deploying to several clusters (the field\'s own help, not a notice above it)',
           'this platform when deploying to several clusters' in prop['description'], True)
    return f


def check_the_secret_is_typed_and_never_read(chart):
    f = []
    w = chart.get('Form', 'register-cluster')['spec']['widgetData']
    props = w['schema']['properties']
    expect(f, 'five typed fields', sorted(props), ['name', 'namespace', 'secretKey', 'secretName', 'secretNamespace'])
    expect(f, 'all required', sorted(w['schema']['required']), sorted(props))
    expect(f, 'no field takes kubeconfig text', [k for k, v in props.items() if v.get('format') in ('textarea', 'password') or 'x-krateo-secret' in v], [])
    expect(f, 'the key defaults to the conventional one', props['secretKey'].get('default'), 'kubeconfig')
    ra = chart.get('RESTAction', 'cluster-register-formdef')
    expect(f, 'the RESTAction reads namespaces and blueprints, as the caller, and nothing else',
           [(s['path'], s['verb']) for s in ra['spec']['api']],
           [('/api/v1/namespaces', 'GET'), ('/apis/core.krateo.io/v1alpha1/compositiondefinitions', 'GET')])
    for doc in chart.docs:
        if doc.get('kind') in ('RESTAction', 'Form', 'Button'):
            blob = json.dumps(doc.get('spec'))
            expect(f, f'{doc["kind"]} {doc["metadata"]["name"]} names no Secret read', bool(re.search(r'/secrets|"secrets"', blob)), False)
    writes = []
    for doc in chart.docs:
        spec = doc.get('spec') or {}
        for r in (spec.get('resourcesRefs') or {}).get('items', []) + [t['template'] for t in spec.get('resourcesRefsTemplate') or []]:
            if r.get('verb') in ('POST', 'PUT', 'PATCH', 'DELETE') and doc['metadata']['name'] == 'register-cluster':
                writes.append((r['verb'], r.get('resource')))
    expect(f, 'the register form\'s one write is a POST of kubernetestargets', writes, [('POST', 'kubernetestargets')])
    return f


def check_the_notices_say_what_the_person_needs(chart):
    f = []
    out, _ = formdef(chart, ns_items('krateo-system'), [])
    w = form(chart, out, 'register (notices)')
    titles = [n['title'] for n in w['notices']]
    expect(f, 'ONE notice, not three stacked above the first field (G9: about 450px before any field)', titles, ['Before you register'])
    [n] = w['notices']
    body = ' '.join(x['text'] for x in n['paragraphs'])
    expect(f, 'the notice text is keyed paragraphs (frontend: notices[].paragraphs), so Italian has it', [x['textKey'] for x in n['paragraphs']], ['app.clusters.register-note.credential', 'app.clusters.register-note.credential-inline', 'app.clusters.register-note.cluster-needs'])
    expect(f, 'it says what the person needs: the credential (its two shapes, typed, never read), 1.36, the API reachable, the identity\'s rights, a registry',
           [s in body for s in ('full kubeconfig', 'token and a server', 'never reads', 'Kubernetes 1.36 or later', 'can reach', 'install CRDs', 'registry the cluster can reach')],
           [True] * 7)
    expect(f, 'the kubeconfig must hold the credential itself: the sign-in command is named and refused, in a paragraph of its own (2.13.183)',
           ['signs in through a command' in n['paragraphs'][1]['text'], 'is refused' in n['paragraphs'][1]['text']], [True, True])
    expect(f, 'read in a row, the three paragraphs do not say a thing twice: each opens differently and the refusal is said once',
           (len({x['text'].split()[0:3].__str__() for x in n['paragraphs']}), body.count('is refused')), (3, 1))
    expect(f, 'the detail is behind the fold, and the link is there as text to copy, not in the body', (
           [s in n['details'] for s in ('External Secrets', 'remote-target-credentials.md', 'bind and escalate', 'remote-target-rbac.yaml', 'authorized networks')],
           'https://' in body), ([True] * 5, False))
    expect(f, 'the reserved name and the namespace rule are the fields\' help, not said again here', ('reserved' in body, 'namespace you choose' in body), (False, False))
    expect(f, 'a plain info notice', n.get('type'), None)
    # CLU-1: the same checklist as the empty registry's: the exact command that creates the Secret, from the one define,
    # under Details, and said in the body to be there.
    steps = chart.get('Markdown', 'clusters-empty-steps')['spec']['widgetData']['markdownParams']['command']
    expect(f, 'the notice carries the same command as the empty registry\'s checklist, as its own code block (frontend C4), not folded into Details',
           (n['code'] == steps, 'kubectl' in n['details'], [c['textKey'] for c in n['checklist']]), (True, False, ['app.clusters.register-check.secret', 'app.clusters.register-check.version', 'app.clusters.register-check.reach']))
    return f


def check_the_wizard_and_the_page(chart):
    f = []
    for kind, name in (('Steps', 'register-wizard'), ('Card', 'register-cluster-card'), ('Flex', 'page-clusters-register')):
        tbi.resolved_widget(chart, kind, name, {}, {}, f'{kind} {name}')
    st = chart.get('Steps', 'register-wizard')['spec']['widgetData']
    expect(f, 'three steps, Connect active, Review while the form reviews', ([i['title'] for i in st['items']], st['current'], st['reviewCurrent']),
           (['Connect', 'Review', 'Verify'], 0, 1))
    w = chart.get('Form', 'register-cluster')['spec']['widgetData']
    expect(f, 'the Form reviews before it writes', w.get('reviewBeforeSubmit'), True)
    expect(f, 'its buttons', (w['buttonConfig']['primary']['label'], w['buttonConfig']['secondary']), ('Register cluster', {'label': 'Cancel', 'labelKey': 'app.clusters.register.cancel', 'navigateTo': '/clusters'}))
    page = chart.get('Flex', 'page-clusters-register')['spec']['widgetData']
    expect(f, 'the page: header, steps, form card', [i['resourceRefId'] for i in page['items']], ['clusters-register-page-header', 'register-wizard', 'register-cluster-card'])
    expect(f, 'allowedResources covers them', sorted(page['allowedResources']), ['cards', 'pageheaders', 'steps'])
    expect(f, 'the card holds the form', [i['resourceRefId'] for i in chart.get('Card', 'register-cluster-card')['spec']['widgetData']['items']], ['register-cluster-form'])
    expect(f, 'the Register entry navigates to the page', chart.get('Button', 'register-cluster')['spec']['widgetData']['actions']['navigate'][0]['path'], '/clusters/register')
    return f


CHECKS = [check_the_body_names_the_namespace_the_person_chose, check_the_post_ref_and_the_body_agree,
          check_the_namespace_choices_are_where_the_caller_may_create, check_hub_cannot_be_registered,
          check_the_secret_is_typed_and_never_read, check_the_notices_say_what_the_person_needs, check_the_wizard_and_the_page]


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('clusters-page')
        print(f'validating against frontend-crds {version}, the floor clusters-page declares')
    chart = tbi.Chart(tbi.render(CHART_DIR))
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
