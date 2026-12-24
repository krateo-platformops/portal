#!/usr/bin/env python3
"""Who gave a share: the stamping policy of the settings-page chart.

  1. The Kyverno MutatingPolicy renders only when `creatorStamp.enabled` (default off, as the compositions' and the agents' stamp).
  2. It reaches only what it must: roles and rolebindings of rbac.authorization.k8s.io on CREATE and UPDATE, and the label
     krateo.io/shared-composition is in the webhook's own objectSelector (not only in a condition), so an object without it never makes the trip.
  3. It does not fail closed: with Kyverno down a share must still be removable.
  4. It is called only when it matters (a create, or a stamp that differs from the stored one) and its expressions write the request's own user on a
     create, keep the stored value on an update and remove a typed one.
  5. The page's own writes (the share form, Finish sharing) carry the label the policy selects, so what the form writes is what the policy stamps.
The policy RUN (create, typed stamp, update, unlabelled Role, Kyverno down) is proved on kind with Kyverno itself.

Usage: test-share-created-by.py. Needs helm. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'settings-page')
fails = []


def expect(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


def render(*sets):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        shutil.copytree(CHART, copy)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0')
        open(meta, 'w', encoding='utf-8').write(text)
        args = ['helm', 'template', 'rel', copy] + [a for s in sets for a in ('--set', s)]
        done = subprocess.run(args, capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return [d for d in yaml.safe_load_all(done.stdout) if d]


def main():
    off = [d for d in render() if d['kind'] == 'MutatingPolicy']
    on = [d for d in render('creatorStamp.enabled=true') if d['kind'] == 'MutatingPolicy']
    expect('CONTROL: the policy is not rendered by default', off, [])
    expect('enabled: exactly one policy', [d['metadata']['name'] for d in on], ['share-created-by'])
    spec = on[0]['spec']
    mc = spec['matchConstraints']
    expect('the label is in the webhook selector, so an unlabelled object never reaches Kyverno', mc.get('objectSelector'), {'matchLabels': {'krateo.io/shared-composition': 'true'}})
    expect('one rule: roles and rolebindings of the rbac group, create and update', [(r['apiGroups'], r['resources'], sorted(r['operations'])) for r in mc['resourceRules']],
           [(['rbac.authorization.k8s.io'], ['roles', 'rolebindings'], ['CREATE', 'UPDATE'])])
    expect('no namespace or other selector widens it', sorted(k for k in mc if k not in ('objectSelector', 'resourceRules')), [])
    expect('admission only: it reads request.userInfo, which a background scan does not have, and Kyverno then asks no read right for it', spec.get('evaluation'), {'background': {'enabled': False}})
    expect('it does not fail closed: with Kyverno down a share must still be removable', spec['failurePolicy'], 'Ignore')
    cond = spec['matchConditions'][0]['expression']
    expect('called only on a create or when the stamp differs from the stored one', ('CREATE' in cond, 'oldObject' in cond), (True, True))
    expr = spec['mutations'][0]['applyConfiguration']['expression']
    expect('a create writes the request user over whatever the object brought (no "+(...)" keep-existing anchor)', ('request.userInfo.username' in expr, '+(' in expr), (True, False))
    expect('an update puts the stored value back', 'oldObject.metadata.annotations["krateo.io/created-by"]' in expr, True)
    expect('a typed stamp where there was none is removed on an update', 'op: "remove"' in spec['mutations'][1]['jsonPatch']['expression'], True)
    # What the form writes carries the label the policy selects (every write of a share sets it).
    forms = ''
    # the writes of the form are defined once in _share-form.tpl (the drawer on the composition's page shares it), the Finish write stays in the table
    for name in ('form.access-share.yaml', '_share-form.tpl', 'table.access-shared.yaml'):
        forms += open(os.path.join(CHART, 'templates', name), encoding='utf-8').read()
    expect('the share form and Finish sharing label every Role and RoleBinding they write (four in the form, one in Finish) krateo.io/shared-composition: "true"', len(re.findall(r'"krateo\.io/shared-composition":"true"', forms)) >= 5, True)


main()
for f in fails:
    print('FAIL:', f)
print(f'test-share-created-by: {len(fails)} failure(s)')
sys.exit(len(fails))
