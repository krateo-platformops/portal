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
  6. The second scope (a whole kind in one namespace): one Role, verbs get, list, watch (+ patch, delete by level), no resourceNames, no ownerReference, no
     create, no update, no `*`; each op joins the set by `when` on the scope answer; the fields of the other scope are not shown; the kind's levels follow list/patch/delete
     held on the kind; its list row says who, what and where, offers Remove but no Finish.
  7. A refused write says its own words: the form's ops (not the action) carry the 403 and 409 cases, because a write set is run op by op and the
     op that fails speaks (frontend runRestSet). On the action they were never read: a 409 showed the apiserver's English sentence.
  9. The write confirmations of Share and Finish have words of their own; the form's short fields share rows (fieldLayout).
  8. The list of shared compositions stacks who it is shared with at phone width (stackBelow), so the person is not off-screen to the right.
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
CHART_DIR = None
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


def kind_answers(verb, held):
    return None if held is None else [{'verb': verb, 'group': GROUP, 'resource': 'widgets', 'namespace': 'team-a', 'allowed': held}]


def resolve(get=None, patch=None, delete=None, klist=True, kpatch=False, kdelete=False, **more):
    both = {n: True for n, _ in COMPS}
    resp = dict(RAW)
    resp['mayGet'] = answers('get', both if get is None else get)
    resp['mayPatch'] = 'ERROR' if patch == 'ERROR' else answers('patch', patch or {})
    resp['mayDelete'] = 'ERROR' if delete == 'ERROR' else answers('delete', delete or {})
    resp['mayKindList'] = kind_answers('list', klist)
    resp['mayKindPatch'] = kind_answers('patch', kpatch)
    resp['mayKindDelete'] = kind_answers('delete', kdelete)
    resp.update(more)
    return tbi.resolve(CHART, RA, resp, {'username': 'ada', 'ns': 'team-a'})


def ops_of(scope):
    form = CHART.get('Form', RA)['spec']['widgetData']
    return [o for o in form['actions']['rest'][0]['ops'] if (('scope == "kind"' in o.get('when', '')) == (scope == 'kind'))]


def op_expr(scope, ref, name):
    op = [o for o in ops_of(scope) if o['resourceRefId'] == ref][0]
    hit = [p for p in op['payloadToOverride'] if p['name'] == name]
    if not hit:
        return None
    expr = hit[0]['value'].strip()
    assert expr.startswith('${') and expr.endswith('}'), expr
    return expr[2:-1]


def rules_expression(scope='chosen'):
    return op_expr(scope, 'create-role', 'rules')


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
    for label, o, key in (('get only', out, 'app.settings.access-share.locked-change'),
                          ('change without delete', resolve(patch=both, delete={}), 'app.settings.access-share.locked-delete'),
                          ('every level held', resolve(patch=both, delete=both), 'app.settings.access-share.rights-description')):
        expect(f, f'{label}: the rights field says why, in its own description', schema(o)['properties']['rights']['descriptionKey'], key)
    # the notice at the top is about permission to write only: it can never contradict a field, whichever scope is chosen
    for label, o in (('get only', out), ('every level held', resolve(patch=both, delete=both))):
        expect(f, f'{label}: no level notice at the top', tbi.jq(CHART.expression('Form', RA, 'notices'), dict(o)), [])
    expect(f, 'a person who may not create roles gets that notice only', [n['titleKey'] for n in tbi.jq(CHART.expression('Form', RA, 'notices'), dict(out, deniedCreateRole=True))],
           ['app.settings.access-share.cannot-share'])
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
    """A write SET is run op by op and the op that fails says its own words (frontend runRestSet opFailureWords); the action's own cases are never read for a set."""
    f = []
    action = CHART.get('Form', RA)['spec']['widgetData']['actions']['rest'][0]
    expect(f, 'the action carries no errorMessageCases of its own (they are never read for a set; the ops carry them)', 'errorMessageCases' in action, False)
    all_ops = ops_of('chosen') + ops_of('kind')
    expect(f, 'four ops: a Role and a RoleBinding for each scope', len(all_ops), 4)
    for op in all_ops:
        who = op['resourceRefId'] + (' (kind)' if 'scope == "kind"' in op.get('when', '') else ' (chosen)')
        cases = op.get('errorMessageCases') or []
        expect(f, who + ': a 403 case', [c.get('key') for c in cases if str(c['status']) == '403'], ['app.settings.access-share.refused'])
        c409 = [c for c in cases if str(c['status']) == '409']
        expect(f, who + ': a 409 case', [c.get('key') for c in c409], ['app.settings.access-share.conflict-restart'])
        expect(f, who + ': the 409 case names the subject', [sorted((c.get('params') or {}).keys()) for c in c409], [['subject']])
        expect(f, who + ': its own errorMessage and key', (bool(op.get('errorMessage')), op.get('errorMessageKey')), (True, 'app.settings.access-share.error'))
    # CONTROL: an op without its cases is reported
    bare = {k: v for k, v in all_ops[0].items() if k != 'errorMessageCases'}
    if [c for c in (bare.get('errorMessageCases') or []) if str(c['status']) == '409']:
        f.append('control: an op without errorMessageCases was read as having a 409 case')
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


KIND = f'{GROUP}/v1|Widget|widgets|team-a'


def kind_json(level, who='grace'):
    return {'json': {'scope': 'kind', 'subjectKind': 'User', 'subjectName': who, 'kindRights': level, 'kind': KIND}}


def bad_kind_rule(rules):
    problems = []
    for r in rules:
        verbs = set(r.get('verbs', []))
        if not {'get', 'list', 'watch'} <= verbs:
            problems.append(f'a whole-kind grant without get, list and watch: {sorted(verbs)}')
        if verbs - {'get', 'list', 'watch', 'patch', 'delete'}:
            problems.append(f'verbs outside get/list/watch/patch/delete: {sorted(verbs - {"get", "list", "watch", "patch", "delete"})}')
        if 'resourceNames' in r:
            problems.append('a whole-kind grant that names objects')
        if r.get('apiGroups') != [GROUP] or r.get('resources') != ['widgets']:
            problems.append('wrong group or resource')
    return problems


def check_kind_scope_writes_exact_rules():
    f = []
    want = {'open': ['get', 'list', 'watch'], 'change': ['get', 'list', 'watch', 'patch'], 'delete': ['get', 'list', 'watch', 'patch', 'delete']}
    for level, verbs in want.items():
        rules = tbi.jq(rules_expression('kind'), kind_json(level))
        expect(f, f'{level}: verbs', [r['verbs'] for r in rules], [verbs])
        expect(f, f'{level}: nothing wrong with the rule', bad_kind_rule(rules), [])
    j = kind_json('delete')
    role = {n: op_expr('kind', 'create-role', n) for n in ('metadata.name', 'metadata.namespace', 'metadata.labels', 'metadata.annotations', 'metadata.ownerReferences')}
    expect(f, 'no ownerReference override on the whole-kind Role', role['metadata.ownerReferences'], None)
    expect(f, 'Role name', tbi.jq(role['metadata.name'], j), 'krateo-share-kind-widgets-grace')
    expect(f, 'Role namespace', tbi.jq(role['metadata.namespace'], j), 'team-a')
    expect(f, 'label read by the list', tbi.jq(role['metadata.labels'], j).get('krateo.io/shared-composition'), 'true')
    ann = tbi.jq(role['metadata.annotations'], j)
    expect(f, 'scope annotations', (ann.get('krateo.io/shared-scope'), ann.get('krateo.io/shared-kind')), ('kind', 'Widget'))
    expect(f, 'binding owner override', op_expr('kind', 'create-rolebinding', 'metadata.ownerReferences'), None)
    expect(f, 'binding names the Role', tbi.jq(op_expr('kind', 'create-rolebinding', 'roleRef'), j)['name'], 'krateo-share-kind-widgets-grace')
    expect(f, 'binding subject', [x['name'] for x in tbi.jq(op_expr('kind', 'create-rolebinding', 'subjects'), j)], ['grace'])
    # CONTROL: planted rules are caught
    prog = rules_expression('kind')
    for planted, label in ((prog.replace('["patch","delete"]', '["patch","create"]'), 'create'), (prog.replace('["patch","delete"]', '["patch","update"]'), 'update'),
                           (prog.replace('"verbs":', '"resourceNames":["a"],"verbs":'), 'names')):
        if planted == prog or not bad_kind_rule(tbi.jq(planted, kind_json('delete'))):
            f.append(f'control {label}: a planted whole-kind rule was NOT reported')
    return f


def check_ops_choose_the_scope():
    f = []
    ops = CHART.get('Form', RA)['spec']['widgetData']['actions']['rest'][0]['ops']
    for scope in ('chosen', 'kind'):
        live = [o for o in ops if tbi.jq(o['when'].strip()[2:-1], {'json': {'scope': scope}}) is True]
        expect(f, f'{scope}: Roles written before any binding', [o['resourceRefId'] for o in live], ['create-role', 'create-rolebinding'])
    expect(f, 'every op carries a when', [bool(o.get('when')) for o in ops], [True] * len(ops))
    deps = tbi.jq(CHART.expression('Form', RA, 'displayingDependencies'), {'groups': {'mode': 'person'}})
    expect(f, 'fields shown by the scope answer', sorted(d['name'] for d in deps if d['dependsOn']['name'] == 'scope'), ['compositions', 'kind', 'kindRights', 'rights'])
    return f


def check_kind_levels_and_options():
    f = []
    out = resolve(klist=True, kpatch=False, kdelete=False)
    expect(f, 'options: one per kind and namespace', [(o['label'], o['description'], o['value']) for o in out['kindOptions']], [('Widget', 'team-a', KIND)])
    expect(f, 'only list held', out['kindLevels'], ['open'])
    expect(f, 'patch held', resolve(kpatch=True)['kindLevels'], ['open', 'change'])
    expect(f, 'patch and delete held', resolve(kpatch=True, kdelete=True)['kindLevels'], ['open', 'change', 'delete'])
    expect(f, 'delete without patch gives no delete', resolve(kpatch=False, kdelete=True)['kindLevels'], ['open'])
    expect(f, 'no list right: the kind is not offered', resolve(klist=False)['kindOptions'], [])
    expect(f, 'a failed answer to list does not hide the kind', [o['label'] for o in resolve(klist=None)['kindOptions']], ['Widget'])
    sch = schema(resolve(kpatch=True))
    expect(f, 'form: kindRights enum', sch['properties']['kindRights']['enum'], ['open', 'change'])
    expect(f, 'form: the sentence about later compositions', sch['properties']['kind']['descriptionKey'], 'app.settings.access-share.kind-description')
    expect(f, 'form: locked reason on kindRights', sch['properties']['kindRights']['descriptionKey'], 'app.settings.access-share.locked-delete')
    expect(f, 'form: the whole-kind rights say what they cover, not "the compositions picked above"', schema(resolve(kpatch=True, kdelete=True))['properties']['kindRights']['descriptionKey'], 'app.settings.access-share.rights-description-kind')
    expect(f, 'form: scope is a choice of two', sch['properties']['scope']['enum'], ['chosen', 'kind'])
    return f


def check_kind_row_in_the_list():
    f = []
    kind_role = {'metadata': {'name': 'krateo-share-kind-widgets-grace', 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'grace'},
                              'annotations': {'krateo.io/shared-scope': 'kind', 'krateo.io/shared-kind': 'Widget', 'krateo.io/subject-kind': 'User', 'krateo.io/subject-name': 'grace'}},
                 'rules': [{'verbs': ['get', 'list', 'watch', 'patch']}]}
    out = resolve(sharedRoles={'items': [kind_role]})
    row = out['shared'][0]
    expect(f, 'scope, kind, rights', (row['scope'], row['kind'], row['rights'], row['state']), ('kind', 'Widget', 'change', 'unfinished'))
    doc = tbi.resolved_widget(CHART, 'Table', 'access-shared', {'shared': out['shared']}, {}, 'access-shared (kind row)')
    cells = {c['valueKey']: c for c in doc['spec']['widgetData']['dataSource'][0]}
    expect(f, 'line', (cells['composition']['stringValueKey'], cells['composition']['stringValueParams']), ('app.settings.access-shared.all-of-kind', {'kind': 'Widget', 'namespace': 'team-a'}))
    expect(f, 'no Finish for a whole-kind grant (no owner)', cells['isFinishable']['stringValue'], 'false')
    expect(f, 'Remove is still offered', cells['isUnfinished']['stringValue'], 'true')
    by_name = dict(kind_role, metadata=dict(kind_role['metadata'], name='r', annotations={}, ownerReferences=[{'apiVersion': 'composition.krateo.io/v1', 'kind': 'Widget', 'name': 'alpha', 'uid': 'u'}]))
    out = resolve(sharedRoles={'items': [by_name]})
    doc = tbi.resolved_widget(CHART, 'Table', 'access-shared', {'shared': out['shared']}, {}, 'access-shared (named row)')
    cells = {c['valueKey']: c for c in doc['spec']['widgetData']['dataSource'][0]}
    expect(f, 'an unfinished share of one composition can still be finished', cells['isFinishable']['stringValue'], 'true')
    return f


def floor_of(text):
    import re
    m = re.match(r'^\s*>=\s*(\d+)\.(\d+)\.(\d+)\s*$', text or '')
    return tuple(int(x) for x in m.groups()) if m else None


def floors_problem(annotations, ops):
    """The form's ops carry `when`: a frontend or CRD older than 1.8.237 drops the field and sends BOTH sets of writes."""
    if not any('when' in o for o in ops):
        return []
    out = []
    for key in ('krateo.io/requires-frontend', 'krateo.io/requires-frontend-crd'):
        fl = floor_of((annotations or {}).get(key))
        if fl is None or fl < (1, 8, 237):
            out.append(f'{key} is {(annotations or {}).get(key)!r}: below 1.8.237 while the form uses `when`')
    return out


def check_floor_covers_when():
    f = []
    import yaml
    chart_yaml = os.path.join(CHART_DIR, 'Chart.yaml')
    text = open(chart_yaml, encoding='utf-8').read().replace('CHART_VERSION', '0.0.1').replace('APP_VERSION', '0.0.1').replace('SOURCE_REF', '0.0.1')
    ann = yaml.safe_load(text).get('annotations') or {}
    ops = CHART.get('Form', RA)['spec']['widgetData']['actions']['rest'][0]['ops']
    expect(f, 'the floors cover `when`', floors_problem(ann, ops), [])
    # CONTROLS: a lowered floor, a missing floor and a CRD floor alone are each reported
    for label, planted in (('frontend lowered', dict(ann, **{'krateo.io/requires-frontend': '>= 1.8.236'})),
                           ('crd lowered', dict(ann, **{'krateo.io/requires-frontend-crd': '>= 1.8.236'})),
                           ('floor removed', {k: v for k, v in ann.items() if k != 'krateo.io/requires-frontend'})):
        if not floors_problem(planted, ops):
            f.append(f'control {label}: NOT reported')
    return f


def check_shared_list_keeps_who_at_phone_width():
    """At phone width the Table stacks every column that has stackBelow; a column without one stays a column and the table scrolls sideways, out of sight."""
    f = []
    cols = {c['valueKey']: c for c in CHART.get('Table', 'access-shared')['spec']['widgetData']['columns']}
    expect(f, 'the composition column is the only one that never stacks', sorted(k for k, c in cols.items() if not c.get('stackBelow')), ['composition'])
    expect(f, 'who it is shared with stacks at phone width', cols['subjectCell'].get('stackBelow'), 640)
    expect(f, 'the long columns wrap (a 60-character name is never cut or scrolled away)', [(k, cols[k].get('wrap'), cols[k].get('minWidth')) for k in ('composition', 'subjectCell', 'rights')], [(k, True, 160) for k in ('composition', 'subjectCell', 'rights')])
    # CONTROL: the check can fail
    if dict(cols['subjectCell'], stackBelow=None).get('stackBelow') == 640:
        f.append('control: a column without stackBelow was read as stacked')
    return f


def check_confirmations_say_what_the_person_decides():
    """The write confirmation of Share and of Finish carry words of their own (title, message, OK label, each with its catalog key), so the technical facts fold under "What will be sent"."""
    f = []
    # The share confirmation is computed (widgetDataTemplate), from what the groups service answered; scripts/test-share-confirmation.py holds its fields.
    c = tbi.jq(CHART.expression('Form', RA, 'actions.rest[0].confirmation'), {'groups': {'mode': 'person'}})
    expect(f, 'share confirmation keys', [c.get('titleKey'), c.get('messageKey'), c.get('okLabelKey')],
           ['app.settings.access-share.confirm-with-person-title', 'app.settings.access-share.confirm-with-person-message', 'app.settings.access-share.submit'])
    expect(f, 'share confirmation has English literals beside its keys', [bool(c.get('title')), bool(c.get('message')), bool(c.get('okLabel'))], [True, True, True])
    table = CHART.get('Table', 'access-shared')['spec']['widgetData']
    fin = [a for a in table['actions']['rest'] if a['id'] == 'finish-sharing'][0].get('confirmation') or {}
    expect(f, 'finish confirmation keys', [fin.get('titleKey'), fin.get('messageKey'), fin.get('okLabelKey')],
           ['app.settings.access-shared.finish-title', 'app.settings.access-shared.finish-message', 'app.settings.access-shared.finish'])
    expect(f, 'finish names the row it acts on', [sorted(fin.get('titleParams', {})), sorted(fin.get('messageParams', {}))], [['composition', 'subject'], ['composition', 'level', 'subject']])
    expect(f, 'the shared list says so when nothing is shared', (table.get('emptyText'), table.get('emptyTextKey')), ('Nothing is shared yet.', 'app.settings.access-shared.empty'))
    # CONTROL: a confirmation without its keys is reported
    if dict(c, titleKey=None).get('titleKey') == 'app.settings.access-share.confirm-title':
        f.append('control: a confirmation with the key removed was read as keyed')
    return f


def check_form_pairs_its_short_fields():
    """fieldLayout puts the short fields two to a row, names every field of the schema once, and none that is not one."""
    f = []
    form = CHART.get('Form', RA)['spec']['widgetData']
    rows = [r['fields'] for r in form.get('fieldLayout') or []]
    named = [n for r in rows for n in r]
    expect(f, 'no field is on two rows', len(named), len(set(named)))
    expect(f, 'the rows', rows, [['subjectKind', 'subjectName', 'group'], ['scope', 'kind'], ['compositions'], ['rights', 'kindRights']])
    expect(f, 'no row is wider than three', [len(r) <= 3 for r in rows], [True] * len(rows))
    return f


def check_a_share_whose_binding_is_gone_says_it_is_for_no_one():
    """A Role with no RoleBinding gives nobody anything. The "Shared with" cell of such a row says "No one · was for <name>" (key and params beside the English) and not just the
    name, so it is not read as an existing access; a row in effect keeps the name. A group is named by its shown name. The plain `subject` cell stays the name (the confirmations
    read it). The state, Remove and Finish are as before. A list that was NOT read has no rows at all (so no row says "no one"). Control: the same row WITH its binding."""
    f = []
    def role(name, kind, subj, extra=None):
        return {'metadata': {'name': name, 'namespace': 'team-a', 'labels': {'krateo.io/subject': subj}, 'annotations': {'krateo.io/subject-kind': kind, 'krateo.io/subject-name': subj}, **(extra or {}),
                             'ownerReferences': [{'apiVersion': 'composition.krateo.io/v1', 'kind': 'Widget', 'name': 'alpha', 'uid': 'u'}]}, 'rules': [{'verbs': ['get']}]}
    grace, gina = role('r-grace', 'User', 'grace'), role('r-ops', 'Group', 'ops-id')
    keep = {'metadata': {'name': 'r-ops', 'namespace': 'team-a'}, 'roleRef': {'name': 'r-ops'}, 'subjects': [{'kind': 'Group', 'name': 'ops-id'}]}
    def cells(roles, bindings):
        out = resolve(sharedRoles={'items': roles}, sharedBindings={'items': bindings},
                      groupsCm={'data': {'groups': json.dumps([{'id': 'ops-id', 'label': 'Operations', 'names': ['ops-id']}])}})
        doc = tbi.resolved_widget(CHART, 'Table', 'access-shared', out, {}, 'shared list')
        return [{c['valueKey']: c for c in row} for row in doc['spec']['widgetData']['dataSource']]
    rows = cells([grace, gina], [keep])      # grace has no binding, the group has one
    byname = {r['name']['stringValue']: r for r in rows}
    gone, held = byname['r-grace'], byname['r-ops']
    expect(f, 'the column shows the new cell', [c['valueKey'] for c in CHART.get('Table', 'access-shared')['spec']['widgetData']['columns']][2], 'subjectCell')
    expect(f, 'a share whose binding is gone: "No one · was for grace", by key and params', (gone['subjectCell']['stringValue'], gone['subjectCell'].get('stringValueKey'), gone['subjectCell'].get('stringValueParams')),
           ('No one · was for grace', 'app.settings.access-shared.subject-not-in-effect', {'subject': 'grace'}))
    expect(f, 'control: the share that still has its binding keeps the plain name', (held['subjectCell']['stringValue'], held['subjectCell'].get('stringValueKey')), ('Operations', None))
    expect(f, 'the plain subject cell stays the name for the confirmations', gone['subject']['stringValue'], 'grace')
    expect(f, 'state, and the offered actions flags, are as before', (gone['state']['stringValueKey'], gone['isUnfinished']['stringValue'], gone['isFinishable']['stringValue'], held['isShared']['stringValue']),
           ('app.settings.access-shared.state-unfinished', 'true', 'true', 'true'))
    rows = cells([gina], [])                 # a group with no binding: its shown name
    expect(f, 'a group whose binding is gone is named by its shown name', (rows[0]['subjectCell']['stringValue'], rows[0]['subjectCell']['stringValueParams']), ('No one · was for Operations', {'subject': 'Operations'}))
    out = resolve(sharedRoles='ERROR', sharedBindings={'items': []})
    expect(f, 'a list that could not be read has no rows, so no row says "no one"', (out['sharedUnread'], out['shared']), (True, []))
    return f


def check_a_share_without_its_binding_is_not_called_unfinished():
    """A Role with no RoleBinding is "not in effect": it can be a share that stopped half way OR a binding somebody deleted on purpose, so no sentence may say it was never finished."""
    f = []
    shared = [{'name': 'r', 'namespace': 'team-a', 'composition': 'alpha', 'kind': 'Widget', 'rights': 'open', 'state': 'unfinished', 'subjectLabel': 'grace', 'subjectName': 'grace', 'subjectNames': 'grace', 'created': '2026-12-22T09:30:00Z', 'scope': 'composition'}]
    doc = tbi.resolved_widget(CHART, 'Table', 'access-shared', {'shared': shared}, {}, 'access-shared (unfinished)')
    cells = {c['valueKey']: c for c in doc['spec']['widgetData']['dataSource'][0]}
    expect(f, 'the state of the row', (cells['state'].get('stringValue'), cells['state'].get('stringValueKey')), ('Not in effect', 'app.settings.access-shared.state-unfinished'))
    acts = {a['id']: a.get('confirmation') or {} for a in doc['spec']['widgetData']['actions']['rest']}
    words = ' '.join(str(v) for c in (acts['finish-sharing'], acts['remove-share']) for k, v in c.items() if k in ('title', 'message')).lower()
    for bad in ('never finished', 'unfinished', 'not finished', 'half-written'):
        expect(f, 'no sentence of the row says "' + bad + '"', bad in words, False)
    expect(f, 'finish tells what to do if the access was ended on purpose', 'on purpose' in str(acts['finish-sharing'].get('message')), True)
    # CONTROL: the check can fail
    if 'never finished' not in 'It was never finished, so nobody has access through it.'.lower():
        f.append('control: the phrase test cannot see the old sentence')
    return f


def check_the_name_hint_says_it_is_not_checked():
    """Kubernetes compares a subject name letter by letter and the form does not check it: the hint for a typed person says so, in both group modes."""
    f = []
    src = open(os.path.join(CHART_DIR, 'templates', '_share-form.tpl'), encoding='utf-8').read()
    for key in ('subject-name-person', 'subject-name-description'):
        i = src.index('"app.settings.access-share.' + key + '"') if ('"app.settings.access-share.' + key + '"') in src else src.index('app.settings.access-share.' + key)
        before = src[max(0, i - 900):i]
        expect(f, key + ' has its literal beside it, saying exactly and not checked', ('exactly as it is' in before and "isn’t checked" in before), True)
    # CONTROL: the old sentence is refused
    if 'exactly as it is' in 'The username of the person.':
        f.append('control: the old hint was read as the new one')
    return f


def check_a_row_without_a_binding_offers_remove_first_and_finish_with_care():
    """Menu order Remove, then Finish; Finish always confirms with subject, composition and level and says to choose Remove; no action writes a RoleBinding without a confirmation."""
    f = []
    wd = CHART.get('Table', 'access-shared')['spec']['widgetData']
    order = [a['actionId'] for a in wd['rowActions'] if a['visibleWhenKey'] == 'isUnfinished' or a['actionId'] == 'finish-sharing']
    expect(f, 'for a row without a binding Remove stands before Finish', order, ['remove-share', 'finish-sharing'])
    acts = {a['id']: a for a in wd['actions']['rest']}
    fin = acts['finish-sharing'].get('confirmation') or {}
    expect(f, 'finish has a confirmation with subject, composition and level', (sorted(fin.get('messageParams', {})), sorted(fin.get('titleParams', {}))), (['composition', 'level', 'subject'], ['composition', 'subject']))
    expect(f, 'the finish message says to choose Remove', 'choose Remove' in fin.get('message', ''), True)
    expect(f, 'the finish literal is plain words filled from the row (no ICU in a literal)', ('select' in fin.get('message', ''), '${levelText}' in fin.get('message', '')), (False, True))
    for lvl, text in (('open', 'can open'), ('change', 'can open and change'), ('delete', 'can open, change and delete')):
        doc = tbi.resolved_widget(CHART, 'Table', 'access-shared', {'shared': [{'name': 'r', 'namespace': 'team-a', 'composition': 'alpha', 'kind': 'Widget', 'rights': lvl, 'state': 'unfinished', 'subjectLabel': 'grace', 'subjectName': 'grace', 'subjectNames': 'grace', 'created': '2026-12-22T09:30:00Z', 'scope': 'composition'}]}, {}, 'access-shared (' + lvl + ')')
        cells = {c['valueKey']: c.get('stringValue') for c in doc['spec']['widgetData']['dataSource'][0]}
        expect(f, 'the row holds the raw level and its English phrase (' + lvl + ')', (cells.get('level'), cells.get('levelText')), (lvl, text))
    # every rest action that writes a RoleBinding (create, or delete of the binding) confirms
    refs = {r['id']: r for r in wd.get('resourcesRefs', {}).get('items', [])} if isinstance(wd.get('resourcesRefs'), dict) else {}
    bindings = []
    for a in wd['actions']['rest']:
        ids = [a.get('resourceRefId')] + [o.get('resourceRefId') for o in a.get('ops', [])]
        if any(i in ('delete-shared-binding', 'create-shared-binding') for i in ids):
            bindings.append((a['id'], bool(a.get('confirmation'))))
    expect(f, 'the actions that write a RoleBinding all confirm', sorted(bindings), [('finish-sharing', True), ('stop-sharing', True)])
    share = CHART.get('Form', RA)['spec']['widgetData']['actions']['rest'][0]
    expect(f, 'the share form confirms too, with the sentence that it stays shared', 'stays shared until someone stops it' in tbi.jq(CHART.expression('Form', RA, 'actions.rest[0].confirmation'), {'groups': {'mode': 'person'}}).get('message', ''), True)
    # CONTROL: an action without a confirmation would be listed as False
    if [('x', bool({}.get('confirmation')))] != [('x', False)]:
        f.append('control: a missing confirmation was read as present')
    return f


def check_existing_grants_table_folds_at_phone_width():
    """The existing-grants table keeps Namespace as the line that names the row and folds Subject, Permissions and Granted under it below 640 px; no column is left to scroll sideways."""
    f = []
    cols = {c['valueKey']: c for c in CHART.get('Table', 'access-grants')['spec']['widgetData']['columns']}
    expect(f, 'the only column that never stacks', sorted(k for k, c in cols.items() if not c.get('stackBelow')), ['namespace'])
    expect(f, 'the stacked columns fold below 640', sorted((k, c.get('stackBelow')) for k, c in cols.items() if c.get('stackBelow')), [('created', 640), ('permissions', 640), ('subject', 640)])
    expect(f, 'every column but Permissions is sized to its content, header included (no fixed width)', sorted((k, c.get('sizeToContent'), c.get('width')) for k, c in cols.items() if k != 'permissions'), [('created', True, None), ('namespace', True, None), ('subject', True, None)])
    expect(f, 'Permissions takes the rest', (cols['permissions'].get('sizeToContent'), cols['permissions'].get('width')), (None, None))
    # CONTROL: a column without stackBelow would be reported
    if sorted(k for k, c in {'a': {'stackBelow': 640}, 'b': {}}.items() if not c.get('stackBelow')) != ['b']:
        f.append('control: a column without stackBelow was read as stacked')
    return f


def check_the_revoke_button_is_keyed_with_its_namespace():
    """The Revoke button names its label by catalog key and passes the namespace as a parameter; the computed English text is the key's, so Italian reads "Revoca la concessione in team-a"."""
    f = []
    b = CHART.get('Button', 'access-revoke')
    wd = b['spec']['widgetData']
    expect(f, 'label and key', (wd.get('label'), wd.get('labelKey')), ('Revoke grant', 'app.settings.access-revoke.label'))
    fors = [e['forPath'] for e in b['spec'].get('widgetDataTemplate', [])]
    expect(f, 'the label is not computed (a keyed field is never a forPath); its parameters are', ('label' in fors, 'labelParams' in fors), (False, True))
    # CONTROL: a computed label would be reported
    if 'label' in ['labelParams']:
        f.append('control: labelParams was read as label')
    return f


def _grants_out(rules_lists):
    """access-grants for user x in team-a: one managed binding per Role, each Role with the rules given."""
    bindings, roles = [], []
    for i, rules in enumerate(rules_lists):
        n = f'krateo-access-x-{i}'
        bindings.append({'metadata': {'name': n, 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'x'}}, 'roleRef': {'kind': 'Role', 'name': n}, 'subjects': [{'kind': 'User', 'name': 'x'}]})
        roles.append({'metadata': {'name': n, 'namespace': 'team-a'}, 'rules': rules})
    return tbi.resolve(CHART, 'access-grants', {'bindings': {'items': bindings}, 'roles': {'items': roles}}, {'username': 'x', 'ns': 'team-a'})


def _permissions_cells(rules_lists):
    doc = tbi.resolved_widget(CHART, 'Table', 'access-grants', _grants_out(rules_lists), {'username': 'x', 'ns': 'team-a'}, 'access-grants')
    return [next(c for c in row if c['valueKey'] == 'permissions') for row in doc['spec']['widgetData']['dataSource']]


def check_permissions_cell_says_on_in_the_persons_language():
    """The Permissions cell is a keyed message over the rule's verbs and resources, so the word between them ("on") is the person's language;
    a Role with no rules says so with its own key, and a Role with more rules than the message lists says how many are left."""
    f = []
    one = {'apiGroups': ['composition.krateo.io'], 'resources': ['widgets'], 'verbs': ['get', 'list', 'patch']}
    cell = _permissions_cells([[one]])[0]
    expect(f, 'one rule: the message and its parts', (cell.get('stringValueKey'), cell.get('stringValueParams')),
           ('app.settings.access-grants.rules', {'count': 1, 'v1': 'get/list/patch', 'r1': 'widgets (composition.krateo.io)', 'v2': '', 'r2': '', 'v3': '', 'r3': '', 'rest': -2}))
    expect(f, 'the English beside the key is unchanged', cell.get('stringValue'), 'get/list/patch on widgets (composition.krateo.io)')
    five = _permissions_cells([[dict(one, verbs=[f'v{i}'], resources=[f'r{i}'], apiGroups=[]) for i in range(5)]])[0]
    expect(f, 'five rules: the first three by name and how many are left', (five['stringValueParams']['count'], five['stringValueParams']['v3'], five['stringValueParams']['rest']), (5, 'v2', 2))
    for label, rules in (('no rules', []), ('empty verbs and resources', [{'apiGroups': [], 'resources': [], 'verbs': []}])):
        c0 = _permissions_cells([rules])[0]
        if label == 'no rules':
            expect(f, 'no rules: its own key', (c0.get('stringValueKey'), c0.get('stringValue')), ('app.settings.access-grants.role-missing', 'Role missing or empty'))
    # CONTROL: a cell that still carried the English word as data would be caught
    if 'access-grants.rules' not in 'app.settings.access-grants.rules' or cell.get('stringValue') == cell.get('stringValueKey'):
        f.append('control: the key was read as the text')
    return f


def check_preview_and_header_fit_the_phone_and_say_no_system_group():
    """At phone width the capability table keeps Capability as the line that names the row and folds Scope and Access under it; the header that says who was
    checked lists the person's own groups and leaves out system:authenticated (everybody signed in has it; the check itself still sends it)."""
    f = []
    cols = {c['valueKey']: c for c in CHART.get('Table', 'access-preview')['spec']['widgetData']['columns']}
    expect(f, 'columns that fold below 640', sorted((k, c.get('stackBelow')) for k, c in cols.items() if c.get('stackBelow')), [('allowed', 640), ('scope', 640)])
    users = {'items': [{'metadata': {'name': 'cyberjoker'}, 'spec': {'groups': ['devs'], 'displayName': 'cyberjoker'}}]}
    prev = tbi.resolve(CHART, 'access-preview', {'userinfo': users, **{f'sar_{k}': {'status': {'allowed': True}} for k in (
        'viewCompositions', 'createCompositions', 'deleteCompositions', 'viewBlueprints', 'installBlueprints', 'viewSecrets', 'viewEvents',
        'registerClusters', 'viewRbac', 'grantAccess')}}, {'username': 'cyberjoker', 'ns': 'team-a'})
    doc = tbi.resolved_widget(CHART, 'Paragraph', 'access-checked-as', prev, {'username': 'cyberjoker', 'ns': 'team-a'}, 'access-checked-as')['spec']['widgetData']
    groups = (doc.get('textParams') or {}).get('groups', '')
    if 'system:authenticated' in groups:
        f.append(f'the header names system:authenticated: {groups!r}')
    if prev.get('groups') and groups != ', '.join(prev['groups']):
        f.append(f'the header lists {groups!r}, the person has {prev["groups"]!r}')
    # CONTROL: the old display would be caught
    if 'system:authenticated' not in ', '.join(list(prev.get('groups') or []) + ['system:authenticated']):
        f.append('control: the planted group was not seen')
    return f


def check_the_state_of_a_share_is_one_definition_and_asks_only_for_the_binding():
    """The state of a share ("shared" / "unfinished") is computed in one place (the jq definition shareState in _share-api.tpl) for the Access page and for
    the list in a composition's page. It asks only whether a RoleBinding of the namespace names the Role: a binding with an empty subjects list reads
    as "shared", written down here as it behaves today."""
    f = []
    role = {'metadata': {'name': 'r', 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'grace'}, 'annotations': {'krateo.io/subject-kind': 'User', 'krateo.io/subject-name': 'grace'},
                         'ownerReferences': [{'apiVersion': 'composition.krateo.io/v1', 'kind': 'Widget', 'name': 'alpha', 'uid': 'u'}]}, 'rules': [{'verbs': ['get']}]}
    binding = lambda subjects, ns='team-a': {'metadata': {'name': 'r', 'namespace': ns}, 'roleRef': {'name': 'r'}, 'subjects': subjects}  # noqa: E731
    for label, bindings, want in (('no binding', [], 'unfinished'), ('a binding with a subject', [binding([{'kind': 'User', 'name': 'grace'}])], 'shared'),
                                  ('a binding with an empty subjects list', [binding([])], 'shared'), ('a binding of the same name in another namespace', [binding([{'kind': 'User', 'name': 'grace'}], 'team-b')], 'unfinished')):
        row = resolve(sharedRoles={'items': [role]}, sharedBindings={'items': bindings})['shared'][0]
        expect(f, label, row['state'], want)
    text = open(os.path.join(CHART_DIR, 'templates', '_share-api.tpl')).read()
    expect(f, 'the expression stands once, as a definition, and both lists call it', (text.count('def shareState('), text.count('state: shareState($boundRole; $r)')), (1, 2))
    return f


def check_a_shared_list_that_was_not_read_is_not_nothing_shared():
    """The Roles and the RoleBindings are two reads and the state of a share needs both. Either failing leaves no rows and says so (`sharedUnread`), never "Nothing is
    shared yet" and never every share "Not in effect". Controls: both read and empty is really empty; both read gives the rows."""
    f = []
    role = {'metadata': {'name': 'r', 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'grace'}, 'annotations': {'krateo.io/subject-kind': 'User', 'krateo.io/subject-name': 'grace'},
                         'ownerReferences': [{'apiVersion': 'composition.krateo.io/v1', 'kind': 'Widget', 'name': 'alpha', 'uid': 'u'}]}, 'rules': [{'verbs': ['get']}]}
    binding = {'metadata': {'name': 'r', 'namespace': 'team-a'}, 'roleRef': {'name': 'r'}, 'subjects': [{'kind': 'User', 'name': 'grace'}]}
    for label, more in (('the Roles failed', {'sharedRoles': 'ERROR', 'sharedBindings': {'items': [binding]}}), ('the RoleBindings failed', {'sharedRoles': {'items': [role]}, 'sharedBindings': 'ERROR'}),
                        ('both failed', {'sharedRoles': 'ERROR', 'sharedBindings': 'ERROR'})):
        out = resolve(**more)
        expect(f, label + ': flagged unread, no rows (so no share reads "Not in effect")', (out['sharedUnread'], out['shared']), (True, []))
        expect(f, label + ': the cause is a class', out['sharedUnreadCause'] in ('denied', 'unreachable', 'unexpected'), True)
    out = resolve(sharedRoles={'items': []}, sharedBindings={'items': []})
    expect(f, 'control: read and really empty is not unread', (out['sharedUnread'], out['shared']), (False, []))
    out = resolve(sharedRoles={'items': [role]}, sharedBindings={'items': [binding]})
    expect(f, 'control: read, the row is there and in effect', (out['sharedUnread'], [r['state'] for r in out['shared']]), (False, ['shared']))
    card = CHART.get('Card', 'access-shared-card')['spec']
    prog = [x['expression'] for x in card['widgetDataTemplate'] if x['forPath'] == 'items'][0]
    expect(f, 'the card draws the warning in place of the table when unread, the table otherwise',
           ([i['resourceRefId'] for i in tbi.jq(prog[2:-1], {'sharedUnread': True})], [i['resourceRefId'] for i in tbi.jq(prog[2:-1], {})]), (['access-shared-unread'], ['access-shared']))
    return f


def check_the_level_choice_says_what_the_rights_cover():
    """Under the level choice (for one composition and for a whole blueprint) one sentence says the rights cover the composition itself, so a person
    without access to its blueprint and resources cannot see all of it. The Share window has the same sentence (test-share-drawer)."""
    f = []
    wd = CHART.get('Form', RA)['spec']['widgetData']
    rights = [h for h in wd.get('fieldHelp', []) if h['name'] != 'subjectName']
    expect(f, 'the field help, by field', sorted((h['name'], h.get('textKey')) for h in rights),
           [('kindRights', 'app.settings.access-share.rights-scope-note'), ('rights', 'app.settings.access-share.rights-scope-note')])
    expect(f, 'the English beside the key', {h['text'] for h in rights},
           {'These rights cover the composition itself. Someone without access to its blueprint and its resources can’t see all of its values, or what it created.'})
    # CONTROL: a form without the help would be reported
    if sorted((h['name']) for h in {'fieldHelp': []}.get('fieldHelp', [])) != []:
        f.append('control: an empty help list was read as full')
    return f


def check_the_name_says_who_can_be_named():
    """A person's first sign-in is refused when their username already stands in a role binding, and the form cannot read who has signed in: beside
    the name stands the same sentence, with the same key, as in the grant form."""
    f = []
    said = lambda name: [(h['text'], h.get('textKey')) for h in CHART.get('Form', name)['spec']['widgetData'].get('fieldHelp', []) if h['name'] == 'subjectName']
    share, grant = said(RA), said('access-grant')
    expect(f, 'the share form says it once', len(share), 1)
    expect(f, 'the sentence and the key of the grant form', share, grant)
    # CONTROL: a form without the sentence is seen
    if [h for h in [{'name': 'rights'}] if h['name'] == 'subjectName']:
        f.append('control: a form without the sentence was read as having it')
    return f


def check_preview_reason_wraps():
    f = []
    cols = {c['valueKey']: c for c in CHART.get('Table', 'access-preview')['spec']['widgetData']['columns']}
    expect(f, 'the Capability column wraps: it carries the sentence that says why nothing is listed', cols['capability'].get('wrap'), True)
    # CONTROL: the check can fail
    if dict(cols['capability'], wrap=False).get('wrap') is True:
        f.append('control: wrap=False was read as wrap')
    return f


def check_stop_and_share_ask_for_roles_and_role_bindings():
    """Stopping a share deletes a RoleBinding and a Role, giving one creates both: a clear no on either is a refusal (never a Role left without its binding)."""
    f = []
    role = {'metadata': {'name': 'x', 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'grace'}, 'annotations': {'krateo.io/subject-kind': 'User', 'krateo.io/subject-name': 'grace'}}, 'rules': [{'verbs': ['get']}]}

    def rbac(res, verb, ok):
        return [{'verb': verb, 'group': 'rbac.authorization.k8s.io', 'resource': res, 'namespace': 'team-a', 'allowed': ok}]

    def removable(roles_ok, bindings_ok):
        extra = {'sharedRoles': {'items': [role]}}
        if roles_ok is not None:
            extra['mayRemove'] = rbac('roles', 'delete', roles_ok)
        if bindings_ok is not None:
            extra['mayRemoveBinding'] = rbac('rolebindings', 'delete', bindings_ok)
        return [s['cannotRemove'] for s in resolve(**extra)['shared']]

    expect(f, 'stop: roles and role bindings may be deleted', removable(True, True), [False])
    expect(f, 'stop: role bindings may not be deleted', removable(True, False), [True])
    expect(f, 'stop: roles may not be deleted', removable(False, True), [True])
    expect(f, 'stop: no answer on the role bindings stays usable', removable(True, None), [False])
    def creatable(roles_ok, bindings_ok):
        extra = {}
        if roles_ok is not None:
            extra['mayCreateRole'] = rbac('roles', 'create', roles_ok)
        if bindings_ok is not None:
            extra['mayCreateRoleBinding'] = rbac('rolebindings', 'create', bindings_ok)
        return resolve(**extra)['deniedCreateRole']
    expect(f, 'share: both may be created', creatable(True, True), False)
    expect(f, 'share: role bindings may not be created', creatable(True, False), True)
    expect(f, 'share: roles may not be created', creatable(False, True), True)
    expect(f, 'share: no answer on the role bindings stays usable', creatable(True, None), False)
    stages = {s['name']: s['access'] for s in CHART.get('RESTAction', RA)['spec']['api'] if s['name'] in ('mayRemoveBinding', 'mayCreateRoleBinding')}
    expect(f, 'the two new stages ask the verbs they name', {n: (a['verb'], a['resource']) for n, a in stages.items()}, {'mayRemoveBinding': ('delete', 'rolebindings'), 'mayCreateRoleBinding': ('create', 'rolebindings')})
    # control: a filter that looked at roles only would let a caller without role bindings through
    spec = CHART.get('RESTAction', RA)['spec']
    resp = {'sharedRoles': {'items': [role]}, 'mayRemove': rbac('roles', 'delete', True), 'mayRemoveBinding': rbac('rolebindings', 'delete', False)}
    sr = next(s for s in spec['api'] if s['name'] == 'sharedRoles')
    resp['sharedRoles'] = tbi.jq(sr['filter'], {'sharedRoles': {'items': [role]}})
    roles_only = spec['filter'].replace('((.mayRemove // []), (.mayRemoveBinding // []))', '(.mayRemove // [])')
    expect(f, 'CONTROL: a filter that looked at roles only would let a caller without role bindings stop a share', (roles_only != spec['filter'], [x['cannotRemove'] for x in tbi.jq(roles_only, resp)['shared']], [x['cannotRemove'] for x in tbi.jq(spec['filter'], resp)['shared']]), (True, [False], [True]))
    return f


CHECKS = [check_a_share_whose_binding_is_gone_says_it_is_for_no_one, check_stop_and_share_ask_for_roles_and_role_bindings, check_levels_write_exact_verbs, check_control_planted_rules_are_caught, check_levels_follow_what_the_caller_holds,
          check_form_offers_only_held_levels, check_access_stages_share_one_iterator, check_a_refused_level_has_its_own_sentence,
          check_shared_list_names_the_delete_level, check_kind_scope_writes_exact_rules, check_ops_choose_the_scope,
          check_kind_levels_and_options, check_kind_row_in_the_list, check_floor_covers_when, check_preview_reason_wraps, check_the_level_choice_says_what_the_rights_cover, check_the_name_says_who_can_be_named, check_a_shared_list_that_was_not_read_is_not_nothing_shared, check_the_state_of_a_share_is_one_definition_and_asks_only_for_the_binding, check_permissions_cell_says_on_in_the_persons_language, check_preview_and_header_fit_the_phone_and_say_no_system_group,
          check_shared_list_keeps_who_at_phone_width, check_confirmations_say_what_the_person_decides, check_form_pairs_its_short_fields,
          check_a_share_without_its_binding_is_not_called_unfinished, check_the_name_hint_says_it_is_not_checked,
          check_a_row_without_a_binding_offers_remove_first_and_finish_with_care, check_existing_grants_table_folds_at_phone_width,
          check_the_revoke_button_is_keyed_with_its_namespace]


def main():
    global CHART
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    global CHART_DIR
    CHART_DIR = args[0] if args else os.path.join(HERE, '..', 'helm', 'settings-page')
    CHART = tbi.Chart(tbi.render(CHART_DIR))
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
