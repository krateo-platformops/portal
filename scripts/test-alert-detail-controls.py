#!/usr/bin/env python3
"""The alert page draws Edit, Pause, Resume and Delete disabled, with the reason, for a caller who may not use them (ALR-1).

The Alerts audit found no gate on the detail's write controls: a caller without update rights met a raw refusal after the click.
alert-detail now asks the caller's own RBAC (an `access` stage, snowplow 1.12.92) about each control's own request, and the Buttons
draw themselves disabled, with `disabledReason`, from its `canUpdate` and `canDelete`. Delete's confirmation says how many
incidents stay.

Four things are checked, over the chart as rendered:
  1. THE PROBE IS THE CONTROL'S REQUEST. mayUpdate and mayDelete are compared with what Edit, Pause, Resume (PATCH) and Delete
     (DELETE) really send: verb, group, resource, namespace and name. A probe that asked about another verb would lock a caller
     out of what they may do, or leave a control open to one who may not, and nothing else would notice.
  2. THE FLAGS. alert-detail's filter is run over every combination of the two probes: a control is off only on an explicit no
     (the review answered, and said no); a probe that was skipped, failed or returned nothing keeps it on, so a failed probe never locks
     an admin out. The flags are always booleans.
  3. THE BUTTONS. Each one's `disabled` expression is run over the flags (true only for an explicit false), and each carries
     `disabledReason` and its catalog key.
  4. DELETE SAYS WHAT STAYS. The confirmation's titleParams name the alert and its messageParams carry the number of the
     alert's incidents (all of them, not only the five the Incidents tab lists, and not another alert's); the catalog message
     (app.alerts.detail.delete-confirm-message-2) is the plural over it.
ALERTS_CHART=<origin/main's chart> is the control: those checks fail there.

Uses `helm` and `jq`. Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import itertools
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('ALERTS_CHART') or os.path.join(os.path.dirname(HERE), 'helm', 'alerts-page')
RELEASE_NS = 'krateo-alerts-page'


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('version: CHART_VERSION', 'version: 0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--namespace', RELEASE_NS, '--set', 'namespace=krateo-alerts'],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip())
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def get(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)


def jq(program, data):
    proc = subprocess.run(_jqprog.argv('jq', program), input=json.dumps(data), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)


def template(expr):
    expr = ' '.join(expr.split())
    assert expr.startswith('${') and expr.endswith('}'), expr
    return expr[2:-1]


def tmpl(button, path):
    for t in button['spec'].get('widgetDataTemplate') or []:
        if t['forPath'] == path:
            return template(t['expression'])
    return None


def run(button, path, data):
    """The value of a button's widgetDataTemplate at `path` over `data`; None when it has none."""
    expr = tmpl(button, path)
    return None if expr is None else jq(expr, data)


def probe(ra, name, item):
    """(verb, group, resource, namespace, name) a probe asks about: its `access` block, rendered for `item`. A probe that is not an `access`
    stage (a POSTed SelfSubjectAccessReview makes the RESTAction uncacheable: lint-ra-write-readers) is a failure to the caller."""
    step = next((s for s in ra['spec']['api'] if s['name'] == name), None)
    if step is None:
        return None
    if 'access' not in step or step.get('verb') or step.get('payload'):
        return ('NOT AN ACCESS STAGE', step.get('verb'), None, None, None)
    a = step['access']
    val = lambda v: jq(template(v), item) if isinstance(v, str) and v.startswith('${') else v
    return (a['verb'], a['group'], a['resource'], val(a.get('namespace')), val(a.get('name')))


def main():
    docs = render()
    f = []
    ra = get(docs, 'RESTAction', 'alert-detail')
    item = {'namespace': 'team-platform', 'name': 'snowplow-errors'}
    gvr = {'apiVersion': 'observability.krateo.io/v1alpha1', 'resource': 'alerts', 'name': 'snowplow-errors', 'namespace': 'team-platform'}

    # 1. Each probe asks about its controls' own request.
    def control(verb):
        return (verb, gvr['apiVersion'].split('/')[0], gvr['resource'], gvr['namespace'], gvr['name'])

    def request(kind, name):
        spec = get(docs, kind, name)['spec']
        t = spec['resourcesRefsTemplate'][0]['template']
        val = lambda v: jq(template(v), {'gvr': gvr}) if isinstance(v, str) and v.startswith('${') else v
        group = val(t['apiVersion']).split('/')[0]
        return ({'PATCH': 'patch', 'DELETE': 'delete'}[t['verb']], group, val(t['resource']), val(t['namespace']), val(t['name']))

    for label, kind, name, stage in [('Edit', 'Form', 'alert-edit', 'mayUpdate'), ('Pause', 'Button', 'alert-detail-pause', 'mayUpdate'),
                                     ('Resume', 'Button', 'alert-detail-resume', 'mayUpdate'), ('Delete', 'Button', 'alert-detail-delete', 'mayDelete')]:
        want, got = request(kind, name), probe(ra, stage, item)
        if got != want:
            f.append(f'{label}: probe {stage} asks about {got}, the control requests {want}')
    if probe(ra, 'mayUpdate', item) is not None and probe(ra, 'mayUpdate', item) != control('patch'):
        f.append(f'mayUpdate asks {probe(ra, "mayUpdate", item)}, not {control("patch")}')

    # Control: a probe put back as a POSTed SelfSubjectAccessReview (what made the RESTAction uncacheable) must be reported, and so must one
    # that asks about another verb.
    import copy as _copy
    for label, edit in (('a POST stage', lambda st: st.update(verb='POST', path='/apis/authorization.k8s.io/v1/selfsubjectaccessreviews')),
                        ('another verb', lambda st: st['access'].update(verb='get'))):
        mut = _copy.deepcopy(ra)
        edit(next(x for x in mut['spec']['api'] if x['name'] == 'mayUpdate'))
        if probe(mut, 'mayUpdate', item) == control('patch'):
            f.append(f'control {label}: the probe check did not notice it')

    # 2. The flags: off only on an explicit no, always booleans.
    prog = ra['spec']['filter']
    alert = {'metadata': {'name': 'snowplow-errors', 'namespace': 'team-platform'}, 'spec': {'displayName': 'Snowplow errors', 'threshold': 5}, 'status': {'state': 'OK'}}

    def inc(n, alert_name='snowplow-errors', state='Resolved'):
        return {'metadata': {'name': f'inc-{n}', 'namespace': 'team-platform', 'creationTimestamp': f'2026-12-{1 + n:02d}T00:00:00Z',
                             'labels': {'observability.krateo.io/alert': alert_name}}, 'status': {'state': state}}

    def page(n_incidents=0, others=0, **probes):
        items = [inc(i) for i in range(n_incidents)] + [inc(100 + i, 'other-alert') for i in range(others)]
        data = {'name': 'snowplow-errors', 'namespace': 'team-platform', 'alert': alert, 'incidents': {'items': items}}
        data.update(probes)
        return jq(prog, data)

    # What an `access` stage leaves under its key: {allowed: bool}, once per iterated item (a list). Disabled only on an explicit no: a review
    # that came back with no answer (an error string, nothing, an empty object or list) leaves the control enabled, as before.
    yes, no = {'allowed': True}, {'allowed': False}
    cases = [('yes', yes, True), ('no', no, False), ('failed', 'ERROR:the review failed', True), ('missing', None, True), ('empty', {}, True),
             ('empty list', [], True), ('as a list, yes', [yes], True), ('as a list, no', [no], False)]
    for (ul, up, uw), (dl, dp, dw) in itertools.product(cases, repeat=2):
        probes = {}
        if up is not None:
            probes['mayUpdate'] = up
        if dp is not None:
            probes['mayDelete'] = dp
        out = page(**probes)
        if (out.get('canUpdate'), out.get('canDelete')) != (uw, dw):
            f.append(f'flags, update {ul} delete {dl}: canUpdate {out.get("canUpdate")!r}, canDelete {out.get("canDelete")!r}; want {uw}, {dw}')
    # A page with no alert (the read failed) still carries the flags and a count.
    out = jq(prog, {'name': 'x', 'namespace': 'team-platform', 'mayUpdate': no, 'mayDelete': no})
    if (out.get('canUpdate'), out.get('canDelete'), out.get('incidentCount')) != (False, False, 0):
        f.append(f'degraded read: {(out.get("canUpdate"), out.get("canDelete"), out.get("incidentCount"))}')

    # 3. The Buttons' `disabled`, and the reason they carry.
    flags = {'edit': ('alert-detail-edit', 'canUpdate'), 'pause': ('alert-detail-pause', 'canUpdate'),
             'resume': ('alert-detail-resume', 'canUpdate'), 'delete': ('alert-detail-delete', 'canDelete')}
    for label, (name, flag) in flags.items():
        b = get(docs, 'Button', name)
        expr = tmpl(b, 'disabled')
        if expr is None:
            f.append(f'{label}: no `disabled` template')
            continue
        if b['spec'].get('apiRef', {}).get('name') != 'alert-detail':
            f.append(f'{label}: apiRef is {b["spec"].get("apiRef")}, not alert-detail')
        for value, want in [(False, True), (True, False)]:
            got = jq(expr, {'canUpdate': True, 'canDelete': True, flag: value})
            if got is not want:
                f.append(f'{label}: {flag}={value} gives disabled={got}, want {want}')
        if jq(expr, {}) is not False:
            f.append(f'{label}: with no flag the button is disabled')
        wd = b['spec']['widgetData']
        key = f'app.alerts.detail.{"delete-denied" if label == "delete" else "edit-denied"}'
        if not wd.get('disabledReason') or wd.get('disabledReasonKey') != key:
            f.append(f'{label}: disabledReason {wd.get("disabledReason")!r}, key {wd.get("disabledReasonKey")!r}, want key {key}')

    # 4. Delete says what stays.
    d = get(docs, 'Button', 'alert-detail-delete')
    rest = d['spec']['widgetData']['actions']['rest'][0]
    if rest.get('requireConfirmation') is not True:
        f.append('Delete: requireConfirmation is off')
    conf = rest.get('confirmation') or {}
    for k in ('titleKey', 'messageKey', 'okLabelKey'):
        if not conf.get(k):
            f.append(f'Delete: confirmation has no {k}')
    for n_alert, others, want_n in [(0, 0, 0), (1, 0, 1), (3, 4, 3), (9, 0, 9)]:
        out = page(n_incidents=n_alert, others=others)
        if out.get('incidentCount') != want_n:
            f.append(f'incidentCount with {n_alert} of this alert and {others} of another: {out.get("incidentCount")}, want {want_n}')
        tparams, mparams = (run(d, 'actions.rest[0].confirmation.' + k, out) for k in ('titleParams', 'messageParams'))
        if tparams != {'name': 'snowplow-errors'} or mparams != {'count': want_n, 'unread': 'no'}:
            f.append(f'Delete confirmation params with {want_n} incidents: title {tparams}, message {mparams}')
    # THE INCIDENTS NOT READ ARE NOT "NO INCIDENTS": the count is 0 for a list nobody saw, so the confirmation is told it was not read
    # and says it could not check, never "This alert has no incidents". CONTROL: a list that was read and is empty is a read 0.
    if conf.get('messageKey') != 'app.alerts.detail.delete-confirm-message-2':
        f.append(f'Delete: messageKey {conf.get("messageKey")!r}, want the -2 key that says an unread list')
    base = {'name': 'snowplow-errors', 'namespace': 'team-platform', 'alert': alert}
    status = [{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}]
    for label, extra, unread in (('read, empty', {'incidents': {'items': []}}, 'no'),
                                 ('refused', {'incidentsError': status}, 'yes'),
                                 ('failed with a Status list', {'incidentsError': [{'code': 503, 'message': 'unavailable'}]}, 'yes'),
                                 ('the stage left nothing', {}, 'yes')):
        out = jq(prog, {**base, **extra})
        got = run(d, 'actions.rest[0].confirmation.messageParams', out)
        if got != {'count': 0, 'unread': unread}:
            f.append(f'Delete confirmation, incidents {label}: params {got}, want count 0 and unread {unread}')
    # The name to type is the alert's own: OK turns on only when it is typed.
    typed = run(d, 'actions.rest[0].confirmation.typeToConfirm', page(n_incidents=1, others=0))
    if typed != {'value': 'snowplow-errors'}:
        f.append(f'Delete: the name to type is {typed}, want the alert name')
    # The title and message are catalog texts filled from those params; neither is a forPath (a keyed field never is).
    for k in ('title', 'message'):
        if tmpl(d, 'actions.rest[0].confirmation.' + k) is not None:
            f.append(f'Delete: confirmation.{k} is a forPath beside its Key')
    for bad in ('three', 'orphan'):
        if bad in json.dumps(conf).lower():
            f.append(f'Delete confirmation says {bad}')

    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: probes match their controls; flags and disabled follow an explicit no; Delete says what stays ({len(f)} failure(s))')
    return min(len(f), 125)


if __name__ == '__main__':
    sys.exit(main())
