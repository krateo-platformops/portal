#!/usr/bin/env python3
"""An edit form waits until the current values are read.

An edit form opens with the values of an existing object. When that object (or a second read its write depends on) was not read, the
form must not invent starting values (a group "none", a preset "viewer", 0 replicas, a key "kubeconfig") and let a save replace the
real ones: it has no fields' values, Save is off (submitDisabled), the form is closed (disabled), it says why (notices, a catalog
key), and the address it would write to stays empty.

Runs the chart's OWN RESTActions and widgetDataTemplates (rendered with helm), for the forms: access-change,
group-describe-form, alert-edit, cluster-detail-edit, component-detail-scale (the Change group and Change password forms of Settings > Users have their own tests, scripts/test-settings-users.py). For each: a read that failed, an object that is not there,
and a CONTROL where everything was read (the form is as before: values, Save on, no notice, an address).

WHAT THIS CANNOT TEST: that a submit that arrives anyway (the keyboard) sends nothing: that is the Form widget's guard (frontend). The
chart's half is that the write address and the values are empty, so there is nothing to send.
Usage: test-edit-forms-refuse-unread.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')
grp = _load('grp', 'test-groups-page.py')
KEY = 'app.shared.edit.values-unread'
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def chart_of(name, sets=()):
    return tbi.Chart(tbi.render(os.path.join(REPO, 'helm', name), sets))


def form(chart, name, out, extras, label):
    return tbi.resolved_widget(chart, 'Form', name, out, extras, label)['spec']['widgetData']


def refuses(label, wd, values_blank):
    """The refusing shape: Save off, closed, the reason by key, and the fields empty."""
    check(f'{label}: Save is off and the form is closed', (wd.get('submitDisabled'), wd.get('disabled')), (True, True))
    check(f'{label}: it says why, by catalog key', [n.get('titleKey') for n in (wd.get('notices') or []) if n.get('type') == 'warning'], [KEY])
    check(f'{label}: no starting values', values_blank, True)


def waits_not(label, wd):
    check(f'{label}: control, read: Save on, open, no unread notice', (wd.get('submitDisabled'), wd.get('disabled'), [n.get('titleKey') for n in (wd.get('notices') or []) if n.get('titleKey') == KEY]), (False, False, []))


def ref_name(chart, form_name, out, extras):
    t = chart.get('Form', form_name)['spec']['resourcesRefsTemplate'][0]['template']
    data = dict(extras)
    data.update(out)
    return tbi.jq(t['name'].strip()[2:-1], data) if str(t['name']).strip().startswith('${') else t['name']


def access_change():
    ch = chart_of('settings-page')
    ex = {'username': 'sam', 'ns': 'dev'}
    binding = {'metadata': {'name': 'b', 'namespace': 'dev', 'labels': {'krateo.io/subject': 'sam'}}, 'subjects': [{'kind': 'User', 'name': 'sam'}], 'roleRef': {'kind': 'Role', 'name': 'r'}}
    role = {'metadata': {'name': 'r', 'namespace': 'dev'}, 'rules': [{'apiGroups': [''], 'resources': ['pods'], 'verbs': ['get', 'list']}]}
    ok = {'bindings': {'items': [binding]}, 'roles': {'items': [role]}}
    out = tbi.resolve(ch, 'access-grants', ok, ex)
    wd = form(ch, 'access-change', out, ex, 'ac-ok')
    waits_not('access-change', wd)
    check('access-change: control, the Role and the preset come from the read', (wd['initialValues']['roleName'], wd['initialValues']['preset']), ('r', 'viewer'))
    check('access-change: control, a Role with no rules is still a preset (viewer), as before', form(ch, 'access-change', tbi.resolve(ch, 'access-grants', {**ok, 'roles': {'items': [{**role, 'rules': []}]}}, ex), ex, 'ac-empty')['initialValues']['preset'], 'viewer')
    cases = (('roles refused', {**ok, 'roles': 'ERROR'}), ('bindings failed', {**ok, 'bindings': 'ERROR:boom'}), ('role not among the roles read', {**ok, 'roles': {'items': []}}),
             ('no grant in this namespace', {**ok, 'bindings': {'items': []}}))
    for lbl, resp in cases:
        out = tbi.resolve(ch, 'access-grants', resp, ex)
        wd = form(ch, 'access-change', out, ex, 'ac-' + lbl)
        iv = wd['initialValues']
        refuses(f'access-change ({lbl})', wd, iv == {'roleName': '', 'roleNamespace': '', 'preset': ''})
        check(f'access-change ({lbl}): no preset "viewer" invented, the Role it would patch has no name', (iv['preset'], iv['roleName'], iv['roleNamespace']), ('', '', ''))
    # A FORM THAT CHANGES ACCESS CHECKS THE RIGHT WHERE THE ROLE IS: the write reference names the Role read, in its namespace
    # (a placeholder with no namespace was checked over the whole cluster, so only a cluster administrator could save, and nobody was told).
    def refs(out):
        data = dict(ex, **out)
        got = []
        for r in ch.get('Form', 'access-change')['spec'].get('resourcesRefsTemplate', []):
            items = tbi.jq(r['iterator'].strip()[2:-1], data)
            got += [{k: (tbi.jq(v[2:-1], it) if str(v).startswith('${') else v) for k, v in r['template'].items()} for it in items]
        return got
    out = tbi.resolve(ch, 'access-grants', ok, ex)
    check('access-change: one PATCH reference, on the Role read, in its namespace',
          [(r['id'], r['verb'], r['resource'], r['name'], r['namespace']) for r in refs(out)], [('patch-role', 'PATCH', 'roles', 'r', 'dev')])
    check('access-change: no placeholder reference is left', ch.get('Form', 'access-change')['spec']['resourcesRefs']['items'], [])
    stage = next(a for a in ch.get('RESTAction', 'access-grants')['spec']['api'] if a['name'] == 'mayChange')
    check('access-change: the right asked is patch on that Role', (stage['access']['verb'], stage['access']['resource'], bool(stage['access'].get('namespace')), bool(stage['access'].get('name'))), ('patch', 'roles', True, True))
    check('access-change: it is asked for the Role in the chosen namespace only', tbi.jq(stage['dependsOn']['iterator'], dict(ex, bindings=[{'subject': 'sam', 'subjects': [{'kind': 'User', 'name': 'sam'}], 'namespace': 'other', 'roleName': 'o'}, {'subject': 'sam', 'subjects': [{'kind': 'User', 'name': 'sam'}], 'namespace': 'dev', 'roleName': 'r'}])), [{'namespace': 'dev', 'name': 'r'}])
    for lbl, may, locked in (('may patch it', [{'allowed': True}], False), ('may not', [{'allowed': False}], True), ('no answer', [], False)):
        wd = form(ch, 'access-change', tbi.resolve(ch, 'access-grants', {**ok, 'mayChange': may}, ex), ex, 'ac-may-' + lbl)
        check(f'access-change ({lbl}): locked only on a clear no', (wd.get('submitDisabled'), wd.get('disabled')), (locked, locked))
        check(f'access-change ({lbl}): the reason, by key, only when locked', [n.get('titleKey') for n in (wd.get('notices') or [])], ['app.settings.user-created.next-no-rights'] if locked else [])


def group_describe():
    ch = grp.tbi.Chart(grp.tbi.render(grp.CHART_DIR, grp.SERVICE))
    out, _ = grp.detail(ch, group=grp.full_group(), people={'items': [], 'next': '', 'total': 0})
    wd = form(ch, 'group-describe-form', out, {'id': 'g-orders'}, 'gd-ok')
    waits_not('group-describe', wd)
    check('group-describe: control, the description is the group\'s', wd['initialValues'], {'description': 'Orders'})
    for lbl, g in (('read refused', grp.Err(grp.DENIED)), ('read failed', grp.Err(grp.status(500, 'InternalError', 'boom'))), ('no such group', grp.Err(grp.status(404, 'NotFound', 'not_found: no such group')))):
        out, _ = grp.detail(ch, group=g)
        wd = form(ch, 'group-describe-form', out, {'id': 'g-orders'}, 'gd-' + lbl)
        refuses(f'group-describe ({lbl})', wd, wd['initialValues'] == {})


def alert_edit():
    ch = chart_of('alerts-page')
    ex = {'name': 'a1', 'namespace': 'ns'}
    crd = {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'properties': {'severity': {'type': 'string'}}}}}}}]}}
    alert = {'metadata': {'name': 'a1', 'namespace': 'ns'}, 'spec': {'severity': 'high'}}
    may = [{'allowed': True}]
    ok = {'crd': crd, 'alert': alert, 'mayUpdate': may}
    out = tbi.resolve(ch, 'alert-editdef', ok, ex)
    wd = form(ch, 'alert-edit', out, ex, 'ae-ok')
    waits_not('alert-edit', wd)
    check('alert-edit: control, its values and its address', (wd['initialValues'], ref_name(ch, 'alert-edit', out, ex)), ({'severity': 'high'}, 'a1'))
    for lbl, resp in (('alert read refused', {**ok, 'alert': 'ERROR'}), ('alert read failed', {**ok, 'alert': 'ERROR:boom'}), ('no such alert', {'crd': crd, 'mayUpdate': may}),
                      ('the caller may not patch it', {**ok, 'mayUpdate': [{'allowed': False}]}),
                      ('the schema and the alert were both not read', {**ok, 'crd': 'ERROR', 'alert': 'ERROR:boom'})):
        out = tbi.resolve(ch, 'alert-editdef', resp, ex)
        wd = form(ch, 'alert-edit', out, ex, 'ae-' + lbl)
        refuses(f'alert-edit ({lbl})', wd, wd['initialValues'] == {})
        check(f'alert-edit ({lbl}): the alert it would patch has no name', ref_name(ch, 'alert-edit', out, ex), '')
    # ONLY the schema was not read: the alert was, so its values and address stay; there are no fields to fill in and nothing may be saved without a schema
    # (a save would write an empty spec). The schema's own sentence says what is wrong; the sentence about the values is for the other cause.
    for lbl, crdresp in (('the schema was not read', 'ERROR'), ('the CRD serves no v1alpha1', {'spec': {'versions': [{'name': 'v2'}]}})):
        out = tbi.resolve(ch, 'alert-editdef', {**ok, 'crd': crdresp}, ex)
        wd = form(ch, 'alert-edit', out, ex, 'ae-' + lbl)
        check(f'alert-edit ({lbl}): the values and the address stay, Save is off, the form says the schema is missing and not that the values are unread',
              (wd['initialValues'], ref_name(ch, 'alert-edit', out, ex), wd.get('submitDisabled'), wd['schema'].get('title'), [n.get('titleKey') for n in (wd.get('notices') or [])]),
              ({'severity': 'high'}, 'a1', True, 'The form can’t be shown', []))


def cluster_edit():
    ch = chart_of('clusters-page')
    ex = {'name': 'c1', 'namespace': 'ns'}
    tgt = {'metadata': {'name': 'c1', 'namespace': 'ns'}, 'spec': {'kubeconfigRef': {'name': 'sec', 'namespace': 'ns', 'key': 'cfg'}}}
    out = tbi.resolve(ch, 'cluster-detail', {'targets': {'items': [tgt]}}, ex)
    wd = form(ch, 'cluster-detail-edit-form', out, ex, 'ce-ok')
    waits_not('cluster-detail-edit', wd)
    check('cluster-detail-edit: control, read: both instructions are there', [n.get('titleKey') for n in wd['notices']], ['app.clusters.edit.notice', 'app.clusters.register-note.credential-inline'])
    check('cluster-detail-edit: control, the Secret it names and its address', (wd['initialValues'], ref_name(ch, 'cluster-detail-edit-form', out, ex)), ({'secretName': 'sec', 'secretNamespace': 'ns', 'secretKey': 'cfg'}, 'c1'))
    check('cluster-detail-edit: control, a target with no key names "kubeconfig", as before', form(ch, 'cluster-detail-edit-form', tbi.resolve(ch, 'cluster-detail', {'targets': {'items': [{**tgt, 'spec': {'kubeconfigRef': {'name': 'sec', 'namespace': 'ns'}}}]}}, ex), ex, 'ce-key')['initialValues']['secretKey'], 'kubeconfig')
    for lbl, resp in (('read refused', {'targets': 'ERROR'}), ('read failed', {'targets': 'ERROR:boom'}), ('not among the targets', {'targets': {'items': []}})):
        out = tbi.resolve(ch, 'cluster-detail', resp, ex)
        wd = form(ch, 'cluster-detail-edit-form', out, ex, 'ce-' + lbl)
        refuses(f'cluster-detail-edit ({lbl})', wd, wd['initialValues'] == {'secretName': '', 'secretNamespace': '', 'secretKey': ''})
        check(f'cluster-detail-edit ({lbl}): the one sentence stands alone: no instruction for filling in a locked form beside it', [n.get('titleKey') for n in wd['notices']], [KEY])
        check(f'cluster-detail-edit ({lbl}): no key "kubeconfig" invented, the target it would patch has no name or namespace, and the payload names none',
              (wd['initialValues']['secretKey'], ref_name(ch, 'cluster-detail-edit-form', out, ex), wd['actions']['rest'][0]['payload']['metadata']), ('', '', {'name': '', 'namespace': ''}))


def component_scale():
    ch = chart_of('observability-page')
    ex = {'name': 'snowplow'}
    dep = {'metadata': {'name': 'snowplow', 'namespace': 'krateo-system'}, 'spec': {'replicas': 2, 'selector': {'matchLabels': {'app': 'snowplow'}}}, 'status': {'readyReplicas': 2}}
    out = tbi.resolve(ch, 'component-detail', {'dep': dep}, ex)
    wd = form(ch, 'component-detail-scale', out, ex, 'cs-ok')
    waits_not('component-detail-scale', wd)
    check('component-detail-scale: control, the replicas it has now and its address', (wd['initialValues'], ref_name(ch, 'component-detail-scale', out, ex)), ({'replicas': 2}, 'snowplow'))
    for lbl, resp in (('read refused', {'dep': 'ERROR'}), ('read failed', {'dep': 'ERROR:boom'}), ('not found', {})):
        out = tbi.resolve(ch, 'component-detail', resp, ex)
        wd = form(ch, 'component-detail-scale', out, ex, 'cs-' + lbl)
        refuses(f'component-detail-scale ({lbl})', wd, wd['initialValues'] == {})
        check(f'component-detail-scale ({lbl}): not 0 replicas (which would stop it), and the Deployment it would patch has no name', ('replicas' in wd['initialValues'], ref_name(ch, 'component-detail-scale', out, ex)), (False, ''))


def main():
    for fn in (access_change, group_describe, alert_edit, cluster_edit, component_scale):
        before = len(failures)
        try:
            fn()
        except Exception as exc:   # a case that cannot even run is a failure, with its name
            failures.append(f'{fn.__name__}: {type(exc).__name__}: {exc}')
        print(f'[{"FAIL" if len(failures) > before else "PASS"}] {fn.__name__}')
    for f in failures:
        print('  - ' + f)
    print(f'{len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
