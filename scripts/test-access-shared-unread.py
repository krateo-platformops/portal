#!/usr/bin/env python3
"""A shared list that could not be read is not "Nothing is shared yet": the warning (Alert access-shared-unread) and the card that chooses it, over the chart's own jq.

The Access page lists the compositions shared with someone from two reads (Roles and RoleBindings). A read that failed must show ONE warning, by the class of
the failure, in place of the table: an empty table would read "Nothing is shared yet", and a failed RoleBinding read would make every share read "Not in effect".
This runs the RESTAction `access-share` filter on what its two steps leave (a read that answered, a refusal, a timeout, another failure, a 404 on the list), then
the widgets' own expressions on that output:

  1. Roles read, none shared, RoleBindings read: no warning, the table, no rows;
  2. Roles refused / timed out / failed another way: the warning, by class (denied, unreachable, unexpected), no table and no rows;
  3. only the RoleBindings failed, with a Role present: still the warning and no rows (no share reads "Not in effect");
  4. both failed: the warning; a 404 on the list (the kind is not served) is a real empty list: no warning;
  5. Roles and RoleBindings read, one share: the table with its row.
CONTROLS: each check is run against a chart broken once in the place it guards (the filter always reading, the class never told apart, the card ignoring the flag,
the failed read answering a row); every one must turn red.

CHART_DIR (settings-page) overrides the chart. Plain jq. Usage: test-access-shared-unread.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tbi)

CHART_DIR = os.environ.get('CHART_DIR', os.path.join(HERE, '..', 'helm', 'settings-page'))
RA = 'access-share'
EXTRAS = {'username': 'ada', 'ns': 'team-a'}
KEYS = {'denied': 'app.settings.access-shared.unread-denied', 'unreachable': 'app.settings.access-shared.unread-unreachable', 'unexpected': 'app.settings.access-shared.unread-unexpected'}
ROLE = {'metadata': {'name': 'r', 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'grace'},
                     'annotations': {'krateo.io/subject-kind': 'User', 'krateo.io/subject-name': 'grace'},
                     'ownerReferences': [{'apiVersion': 'composition.krateo.io/v1', 'kind': 'Widget', 'name': 'alpha', 'uid': 'u'}]}, 'rules': [{'verbs': ['get']}]}
BINDING = {'metadata': {'name': 'r', 'namespace': 'team-a'}, 'roleRef': {'name': 'r'}, 'subjects': [{'kind': 'User', 'name': 'grace'}]}
EMPTY = {'items': []}


def observe(chart, roles, bindings, not_served=False):
    """What the page shows for the two answers: (unread, cause, alert key, card item, number of rows)."""
    if not_served:    # a 404 on the list carries its code; the simulated failure has only text, so the answer is built by hand
        ra = chart.get('RESTAction', RA)['spec']
        data = dict(EXTRAS, sharedRolesError={'code': 404, 'reason': 'NotFound'}, sharedBindingsError={'code': 404, 'reason': 'NotFound'})
        out = tbi.jq(ra['filter'], data)
    else:
        out = tbi.resolve(chart, RA, {'sharedRoles': roles, 'sharedBindings': bindings}, EXTRAS)
    key = tbi.jq(chart.expression('Alert', 'access-shared-unread', 'titleKey'), out)
    card = chart.get('Card', 'access-shared-card')['spec']
    prog = [x['expression'] for x in card['widgetDataTemplate'] if x['forPath'] == 'items'][0].strip()[2:-1]
    items = [i['resourceRefId'] for i in tbi.jq(prog, out)]
    return out.get('sharedUnread'), out.get('sharedUnreadCause'), key, items, len(out.get('shared') or [])


def problems(chart):
    f = []
    warn, table = ['access-shared-unread'], ['access-shared']
    cases = [
        ('1 read and nothing shared', EMPTY, EMPTY, False, (False, '', None, table, 0)),
        ('2a Roles refused', 'ERROR', EMPTY, False, (True, 'denied', KEYS['denied'], warn, 0)),
        ('2b Roles timed out', 'ERROR:context deadline exceeded', EMPTY, False, (True, 'unreachable', KEYS['unreachable'], warn, 0)),
        ('2c Roles failed another way', 'ERROR:an unexpected failure', EMPTY, False, (True, 'unexpected', KEYS['unexpected'], warn, 0)),
        ('3 only the RoleBindings failed, a Role present', {'items': [ROLE]}, 'ERROR', False, (True, 'denied', KEYS['denied'], warn, 0)),
        ('4a both failed', 'ERROR', 'ERROR', False, (True, 'denied', KEYS['denied'], warn, 0)),
        ('4b a 404 on the list is a real empty list', EMPTY, EMPTY, True, (False, '', None, table, 0)),
        ('5 one share, both read', {'items': [ROLE]}, {'items': [BINDING]}, False, (False, '', None, table, 1)),
    ]
    for label, roles, bindings, not_served, want in cases:
        got = observe(chart, roles, bindings, not_served)
        # the alert's title is only drawn when the warning is; for a read that is fine it is not asserted
        if not want[0]:
            got = got[:2] + (None,) + got[3:]
        tbi.expect(f, label, got, want)
    return f


def broken(chart, how):
    """A copy of the chart with ONE guard removed."""
    docs = copy.deepcopy(chart.docs)
    c = tbi.Chart(docs)
    ra = c.get('RESTAction', RA)['spec']
    if how == 'filter always reads':
        assert '(($errs | length) > 0 and (notServed($errs | flatten) | not)) as $unread' in ra['filter']
        ra['filter'] = ra['filter'].replace('(($errs | length) > 0 and (notServed($errs | flatten) | not)) as $unread', 'false as $unread')
    elif how == 'class never told apart':
        e = [x for x in c.get('Alert', 'access-shared-unread')['spec']['widgetDataTemplate'] if x['forPath'] == 'titleKey'][0]
        assert 'unread-denied' in e['expression']
        e['expression'] = '${ "app.settings.access-shared.unread-unexpected" }'
    elif how == 'card ignores the flag':
        card = c.get('Card', 'access-shared-card')['spec']
        e = [x for x in card['widgetDataTemplate'] if x['forPath'] == 'items'][0]
        e['expression'] = "${ [{resourceRefId: \"access-shared\"}] }"
    elif how == 'failed read answers a row':
        assert 'select($unread | not)' in ra['filter']
        ra['filter'] = ra['filter'].replace('select($unread | not)', 'select(true)')
    return c


def main():
    chart = tbi.Chart(tbi.render(CHART_DIR))
    failed = 0
    f = problems(chart)
    print(f'[{"FAIL" if f else "PASS"}] the warning, the table and the rows for every read')
    for p in dict.fromkeys(f):
        print(f'        {p}')
    failed += bool(f)
    for how in ('filter always reads', 'class never told apart', 'card ignores the flag', 'failed read answers a row'):
        try:
            red = bool(problems(broken(chart, how)))
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            red = True
            print(f'        ({how}: {type(exc).__name__}: {str(exc)[:100]})')
        print(f'[{"PASS" if red else "FAIL"}] CONTROL: with {how}, the checks turn red')
        failed += 0 if red else 1
    print(f'\n{failed} failed')
    return failed


if __name__ == '__main__':
    sys.exit(main())
