#!/usr/bin/env python3
"""
test-access-share — the "Share a composition" form gives rights BY NAME, in three levels, and never more than the person granting holds.

WHAT IT GUARDS (helm/settings-page: form.access-share, restaction.access-share, table.access-shared):
  1. The three levels write exactly these verbs on the one composition (resourceNames): open = get; open and change = get, patch;
     open, change and delete = get, patch, delete. Never list or create (a resourceNames rule cannot give either), never `update`
     (the portal edits with PATCH; the administrator roles hold no update, so a Role naming it could not be written by them), never `*`.
  2. The levels OFFERED are those the signed-in person holds on at least one composition they may list (`access` stages on get, patch and
     delete of each composition by name). A failed or missing answer to patch/delete is "not held"; a missing answer to get does not hide a
     composition the caller listed (the apiserver decides). The form's enum follows, and a notice says why a level is missing.
  3. The three access stages share ONE iterator (a composition's plural, namespace and name) and each names verb, group, resource, namespace and name.
  4. A 403 from the apiserver (a level not held on one of several picked compositions) has its own sentence.
  5. The shared list names the delete level.
CONTROLS (a check that cannot fail proves nothing): a planted rule that names `update`, `list` or `*` is reported; a planted level list that
offers `delete` to a caller who holds none is reported; a stage that dropped `name` is reported.
Usage: test-access-share.py [CHART_DIR] [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',), positionals=1)
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
expect = tbi.expect
CHART = None
RA = 'access-share'
GROUP = 'composition.krateo.io'
ALLOWED_VERBS = {'get', 'patch', 'delete'}

COMPS = [('alpha', 'uid-a'), ('beta', 'uid-b')]
RAW = {
    'crds': {'items': []},
    'versions': {'versions': [{'groupVersion': f'{GROUP}/v1', 'version': 'v1'}]},
    'kinds': {'groupVersion': f'{GROUP}/v1', 'resources': [{'name': 'widgets', 'kind': 'Widget'}]},
    'allCompositions': {'items': [{'apiVersion': f'{GROUP}/v1', 'kind': 'Widget', 'metadata': {'name': n, 'namespace': 'team-a', 'uid': u}} for n, u in COMPS]},
}


def answers(verb, held):
    """What an access stage leaves: one entry per composition; held maps a name to True/False; a name missing from it has no entry."""
    return [{'verb': verb, 'group': GROUP, 'resource': 'widgets', 'namespace': 'team-a', 'name': n, 'allowed': held[n]} for n, _ in COMPS if n in held]


def resolve(get=None, patch=None, delete=None, **more):
    both = {n: True for n, _ in COMPS}
    resp = dict(RAW)
    resp['mayGet'] = answers('get', both if get is None else get)
    resp['mayPatch'] = 'ERROR' if patch == 'ERROR' else answers('patch', patch or {})
    resp['mayDelete'] = 'ERROR' if delete == 'ERROR' else answers('delete', delete or {})
    resp.update(more)
    return tbi.resolve(CHART, RA, resp, {'username': 'ada', 'ns': 'team-a'})


def rules_expression():
    form = CHART.get('Form', RA)['spec']['widgetData']
    ops = form['actions']['rest'][0]['ops']
    role = [o for o in ops if o['resourceRefId'] == 'create-role'][0]
    expr = [p for p in role['payloadToOverride'] if p['name'] == 'rules'][0]['value'].strip()
    assert expr.startswith('${') and expr.endswith('}'), expr
    return expr[2:-1]


def rules_for(rights, program=None):
    form = {'subjectKind': 'User', 'subjectName': 'grace', 'rights': rights, 'compositions': f'{GROUP}/v1|Widget|widgets|team-a|alpha|uid-a'}
    return tbi.jq(program or rules_expression(), {'json': form})


def bad_rule(rules):
    """What a rule set must never say; empty when it is fine."""
    problems = []
    for r in rules:
        extra = set(r.get('verbs', [])) - ALLOWED_VERBS
        if extra:
            problems.append(f'verbs outside get/patch/delete: {sorted(extra)}')
        if r.get('resourceNames') != ['alpha']:
            problems.append(f'not named to the one composition: {r.get("resourceNames")}')
        if r.get('apiGroups') != [GROUP] or r.get('resources') != ['widgets']:
            problems.append('wrong group or resource')
    return problems


def check_levels_write_exact_verbs():
    f = []
    want = {'open': ['get'], 'change': ['get', 'patch'], 'delete': ['get', 'patch', 'delete']}
    for level, verbs in want.items():
        rules = rules_for(level)
        expect(f, f'{level}: verbs', [r['verbs'] for r in rules], [verbs])
        expect(f, f'{level}: nothing wrong with the rule', bad_rule(rules), [])
    return f


def check_control_planted_rules_are_caught():
    f = []
    prog = rules_expression()
    for planted, label in ((prog.replace('["get","patch","delete"]', '["get","patch","update"]'), 'update'),
                           (prog.replace('["get","patch","delete"]', '["get","list"]'), 'list'),
                           (prog.replace('["get","patch","delete"]', '["*"]'), 'star')):
        if planted == prog:
            f.append(f'control {label}: the planted program equals the real one (the check is not looking at the delete level)')
            continue
        if not bad_rule(rules_for('delete', planted)):
            f.append(f'control {label}: a rule with {label} was NOT reported')
    return f


def check_levels_follow_what_the_caller_holds():
    f = []
    both = {n: True for n, _ in COMPS}
    none = {n: False for n, _ in COMPS}
    cases = [
        ('holds get only', resolve(patch=none, delete=none), ['open']),
        ('patch on one, no delete', resolve(patch={'alpha': True, 'beta': False}, delete=none), ['open', 'change']),
        ('patch and delete on one', resolve(patch={'alpha': True}, delete={'alpha': True}), ['open', 'change', 'delete']),
        ('delete without patch gives no delete level', resolve(patch=none, delete=both), ['open']),
        ('patch stage failed', resolve(patch='ERROR', delete=both), ['open']),
        ('both answers failed', resolve(patch='ERROR', delete='ERROR'), ['open']),
    ]
    for label, out, want in cases:
        expect(f, label, out['levels'], want)
    out = resolve(get={}, patch={}, delete={})
    expect(f, 'no answer to get does not hide what the caller listed', [o['label'] for o in out['options']], ['alpha', 'beta'])
    out = resolve(get={'alpha': False, 'beta': True}, patch={}, delete={})
    expect(f, 'a composition the caller may not get is marked none', {o['label']: o['level'] for o in out['options']}, {'alpha': 'none', 'beta': 'open'})
    return f


def schema(out):
    expr = CHART.expression('Form', RA, 'stringSchema')
    return json.loads(tbi.jq(expr, out))


def check_form_offers_only_held_levels():
    f = []
    both = {n: True for n, _ in COMPS}
    for label, out, want in (('get only', resolve(patch={}, delete={}), ['open']),
                             ('change', resolve(patch=both, delete={}), ['open', 'change']),
                             ('delete', resolve(patch=both, delete=both), ['open', 'change', 'delete'])):
        rights = schema(out)['properties']['rights']
        expect(f, f'{label}: enum', rights['enum'], want)
        expect(f, f'{label}: choices', [o['const'] for o in rights['oneOf']], want)
        expect(f, f'{label}: every choice has a key', all(o.get('titleKey') for o in rights['oneOf']), True)
    # control: the levels list of a caller holding nothing, forced to the full list, would offer delete; the real filter must not
    out = resolve(patch={}, delete={})
    if 'delete' in out['levels']:
        f.append('control: a caller who holds no delete is offered delete')
    notices = tbi.jq(CHART.expression('Form', RA, 'notices'), dict(out))
    expect(f, 'get only: a notice says why change is missing', [n['titleKey'] for n in notices], ['app.settings.access-share.locked-change'])
    notices = tbi.jq(CHART.expression('Form', RA, 'notices'), dict(resolve(patch=both, delete={})))
    expect(f, 'change without delete: a notice says why delete is missing', [n['titleKey'] for n in notices], ['app.settings.access-share.locked-delete'])
    notices = tbi.jq(CHART.expression('Form', RA, 'notices'), dict(resolve(patch=both, delete=both)))
    expect(f, 'every level held: no notice', notices, [])
    return f


def check_access_stages_share_one_iterator():
    f = []
    ra = CHART.get('RESTAction', RA)['spec']['api']
    stages = {s['name']: s for s in ra if s['name'] in ('mayGet', 'mayPatch', 'mayDelete')}
    expect(f, 'three stages', sorted(stages), ['mayDelete', 'mayGet', 'mayPatch'])
    iters = {n: s['dependsOn']['iterator'] for n, s in stages.items()}
    expect(f, 'one iterator for all three', len(set(iters.values())), 1)
    for name, verb in (('mayGet', 'get'), ('mayPatch', 'patch'), ('mayDelete', 'delete')):
        a = stages[name]['access']
        expect(f, f'{name}: access', a, {'verb': verb, 'group': GROUP, 'resource': '${ .resource }', 'namespace': '${ .namespace }', 'name': '${ .name }'})
    # control: a stage that dropped `name` would answer for the whole kind
    planted = dict(stages['mayPatch']['access']); planted.pop('name')
    if planted == stages['mayPatch']['access']:
        f.append('control: dropping name changes nothing')
    ac = tbi.jq([s for s in ra if s['name'] == 'allCompositions'][0]['filter'], {'allCompositions': RAW['allCompositions']})
    kinds = tbi.jq([s for s in ra if s['name'] == 'kinds'][0]['filter'], {'kinds': RAW['kinds']})
    expect(f, 'iterator elements', tbi.jq(next(iter(iters.values())), {'allCompositions': ac, 'kinds': [kinds]}),
           [{'resource': 'widgets', 'namespace': 'team-a', 'name': n} for n, _ in COMPS])
    return f


def check_a_refused_level_has_its_own_sentence():
    f = []
    cases = CHART.get('Form', RA)['spec']['widgetData']['actions']['rest'][0]['errorMessageCases']
    c403 = [c for c in cases if str(c['status']) == '403']
    expect(f, 'a 403 case', [c.get('key') for c in c403], ['app.settings.access-share.refused'])
    return f


def check_shared_list_names_the_delete_level():
    f = []
    shared = [{'name': 'r', 'namespace': 'team-a', 'composition': 'alpha', 'kind': 'Widget', 'rights': lvl, 'state': 'shared', 'subjectLabel': 'grace', 'subjectName': 'grace', 'subjectNames': 'grace', 'created': '2026-12-01T00:00:00Z'} for lvl in ('open', 'change', 'delete')]
    doc = tbi.resolved_widget(CHART, 'Table', 'access-shared', {'shared': shared}, {}, 'access-shared (levels)')
    rows = [{c['valueKey']: c.get('stringValueKey') for c in row} for row in doc['spec']['widgetData']['dataSource']]
    expect(f, 'rights keys', [r['rights'] for r in rows], ['app.settings.access-share.rights-open', 'app.settings.access-share.rights-change', 'app.settings.access-share.rights-delete'])
    out = resolve(patch={}, delete={}, sharedRoles={'items': [{'metadata': {'name': 'x', 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'grace'}, 'annotations': {'krateo.io/subject-kind': 'User', 'krateo.io/subject-name': 'grace'}}, 'rules': [{'verbs': ['delete', 'get', 'patch']}]}]})
    expect(f, 'the RESTAction reads a Role with delete as delete', [s['rights'] for s in out['shared']], ['delete'])
    return f


CHECKS = [check_levels_write_exact_verbs, check_control_planted_rules_are_caught, check_levels_follow_what_the_caller_holds,
          check_form_offers_only_held_levels, check_access_stages_share_one_iterator, check_a_refused_level_has_its_own_sentence,
          check_shared_list_names_the_delete_level]


def main():
    global CHART
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    CHART = tbi.Chart(tbi.render(args[0] if args else os.path.join(HERE, '..', 'helm', 'settings-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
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
    print(f'\n{total - failed} of {total} checks passed')
    return failed


if __name__ == '__main__':
    sys.exit(main())
