#!/usr/bin/env python3
"""
test-access-preview — /settings/access/<username> checks the user WITH the groups they have.

The `userinfo` stage looked the user up by `.username`, but a stage filter sees {extras, <stage>}: the
request's params are under `.extras` there. It matched nobody, so every local user was checked without their
groups and an administrator read "No access" ten times (visual audit, 2026-11-24, the demo cluster).

Resolved by test-ra-input-gates' model of snowplow's resolver: the SubjectAccessReviews it would post, and what
the page reads. The control looks the user up as before. JQ=gojq runs the same checks on gojq.
Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('rig', os.path.join(HERE, 'test-ra-input-gates.py'))
rig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rig)
tbi = rig.tbi
failures = 0


def check(name, ok, detail=''):
    global failures
    failures += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{'' if ok else ': ' + str(detail)[:400]}")


USERS = {'items': [{'metadata': {'name': 'admin'}, 'spec': {'groups': ['admins']}},
                   {'metadata': {'name': 'cyberjoker'}, 'spec': {'groups': ['devs']}}]}


def preview(ra, username, users=USERS):
    """(the groups each review is posted with, the page's data). Reviews of `admins` are allowed."""
    responses = {'userinfo': users}
    sars = [s['name'] for s in ra['spec']['api'] if s['name'].startswith('sar_')]
    # First pass: what is asked. A review is answered by who was asked about.
    for name in sars:
        responses[name] = {'status': {'allowed': False}}
    requests, _, _ = rig.resolve(ra, {'username': username}, responses)
    posted = {n: p['spec'] for n, _, p in requests if n in sars}
    for name in sars:
        responses[name] = {'status': {'allowed': 'admins' in posted[name]['groups']}}
    _, _, out = rig.resolve(ra, {'username': username}, responses)
    return posted, out


docs = tbi.render(os.path.join(HERE, '..', 'helm', 'settings-page'))
[ra] = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'access-preview']

posted, out = preview(ra, 'admin')
check('a local user is reviewed with the groups they have',
      len(posted) == 10 and all(p['user'] == 'admin' and p['groups'] == ['admins', 'system:authenticated'] for p in posted.values()),
      posted)
check('and the page says which groups', (out['username'], out['groups'], out['strategy']) == ('admin', ['admins'], 'basic'), out)
check('and what they may do', all(r['allowed'] for r in out['rows']), out['rows'])
posted, out = preview(ra, 'cyberjoker')
check('another user, theirs', all(p['groups'] == ['devs', 'system:authenticated'] for p in posted.values()) and out['groups'] == ['devs'], posted)
posted, out = preview(ra, 'someone@idp')
check('a user of an identity provider: no groups, and said', all(p['groups'] == ['system:authenticated'] for p in posted.values())
      and (out['groups'], out['strategy']) == ([], 'unknown'), out)
check('no username asks about nobody', preview(ra, '')[1]['groups'] == [], '')
before = copy.deepcopy(ra)
for step in before['spec']['api']:
    if step['name'] == 'userinfo':
        assert '.extras.username' in step['filter']
        step['filter'] = step['filter'].replace('(.extras.username)', '.username')
posted, out = preview(before, 'admin')
check('control: looked up by .username, the administrator has no group', out['groups'] == [] and not any(r['allowed'] for r in out['rows']), out)
# Exception-only (P14): the table draws a Tag only for the row that is NOT allowed.
tbl = [d for d in docs if d.get('kind') == 'Table' and d['metadata']['name'] == 'access-preview'][0]
tpl = [e for e in tbl['spec']['widgetDataTemplate'] if e['forPath'] == 'dataSource'][0]['expression']
rows = tbi.jq(tpl.strip()[2:-1], {'available': True, 'rows': [
    {'capability': 'View', 'scope': 'ns', 'allowed': True, 'evaluated': True}, {'capability': 'Delete', 'scope': 'ns', 'allowed': False, 'evaluated': True},
    {'capability': 'Secrets', 'scope': 'ns', 'allowed': False, 'evaluated': False}]})
cell = lambda row: [c for c in row if c['valueKey'] == 'allowed'][0]
check('an allowed row is plain text, not a green tag', (cell(rows[0])['kind'], cell(rows[0])['stringValue'], 'color' in cell(rows[0])) == ('jsonSchemaType', 'Allowed', False), cell(rows[0]))
check('only a row with no access is tagged, in red', (cell(rows[1])['kind'], cell(rows[1])['stringValue'], cell(rows[1])['color']) == ('tag', 'No access', 'red'), cell(rows[1]))
check('a check that was not answered is "Unavailable", never "No access"', (cell(rows[2])['stringValue'], cell(rows[2])['color']) == ('Unavailable', 'default'), cell(rows[2]))
# ONE review failing on its own (the others answered) marks only its row as not evaluated.
responses = {'userinfo': USERS}
sars = [s['name'] for s in ra['spec']['api'] if s['name'].startswith('sar_')]
for name in sars:
    responses[name] = {'status': {'allowed': True}}
responses[sars[3]] = None            # this review answered with an error: no value, only its errorKey
_, _, out = rig.resolve(ra, {'username': 'admin'}, {k: v for k, v in responses.items() if v is not None})
flags = [r['evaluated'] for r in out['rows']]
check('one review failed: only its row is not evaluated', flags.count(False) == 1 and len(flags) == len(sars), flags)
print(f'access preview: {failures} failure(s)')
sys.exit(failures)
