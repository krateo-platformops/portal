#!/usr/bin/env python3
"""The composition page's Audit card (Activity tab), over the rendered chart, with jq.

  - _audit.tpl is a byte-for-byte copy of audit-page's: who sees which rows is /audit's rule.
  - The ClickHouse call is made only for a caller who may list this namespace's audit trail
    (auditrecords.audit.krateo.io), and only for a namespace and a name that are Kubernetes names;
    otherwise the iterator yields nothing and the card says the trail is not shared with them.
  - The SQL, decoded: the composition's namespace and name, 30 days, every outcome, no previews,
    newest first, eight rows, and a count of the whole month.
  - A read that failed, or that brought no ClickHouse answer back, is "could not be read", never an
    empty month.
  - The card: one line per change ("Update"; who and when; a tag "denied · 403" only when it did not go through), each opening
    /audit on it, and "See all N in Audit →" when the month holds more than the eight shown.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse

import yaml


# A namespace as the access stage hands it on: its name and its creation time; a namespace with no creation time is left out (see
# audit.access).
NS_CREATED = '2026-12-22T10:00:00Z'
NS_SINCE = 1797933595  # NS_CREATED minus 5 seconds


def nsl(names, created=NS_CREATED):
    return [{'name': n, 'created': created} for n in names]

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.path.join(ROOT, 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')
NS, NAME = 'krateo-system', 'publish-cb-v2-20261002-1'
POP = ("(ScopeName IN ('github.com/krateo-platformops/snowplow/audit', 'rest-dynamic-controller/audit', "
       "'github.com/krateo-platformops/rest-dynamic-controller/audit', "
       "'github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/access-review/audit', "
       "'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/idp', 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit') OR "
       "(ScopeName = 'github.com/krateo-platformops/authn/audit' AND LogAttributes['krateo.action'] IN "
       "('authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc', 'grant.exchange')))")
_RID = "LogAttributes['krateo.audit.request_id']"
_PH = "LogAttributes['krateo.audit.record_phase']"
_AK = "if(LogAttributes['krateo.audit.affected_user.uid'] != '', LogAttributes['krateo.audit.affected_user.uid'], LogAttributes['krateo.audit.affected_user.name'])"
# Which records count (portal#1058), written out here independently of the chart's define.
_EV = "LogAttributes['krateo.audit.source_event.id']"
# The identity provider's sign-in the platform's own sign-in already shows, written out independently of the chart (test-audit-page.py's IDP_SHOWN).
_IDP = 'github.com/krateo-platformops/identity-lifecycle/audit/idp'
_H, _C = "LogAttributes['krateo.audit.identity_provider.session_sha256']", "LogAttributes['krateo.audit.identity_provider.client_id']"
_R, _T = "LogAttributes['krateo.audit.identity_provider.realm']", 'toUnixTimestamp64Milli(Timestamp)'
_WRITTEN = ("if(LogAttributes['krateo.audit.record_phase'] = 'intent', 'started', "
            "if(LogAttributes['krateo.audit.outcome'] != '', LogAttributes['krateo.audit.outcome'], LogAttributes['outcome']))")
# A refused emergency request is written as a success of the refusal: it reads as no outcome (test-audit-page.py's OUTCOME).
_DECISION = ("if(LogAttributes['krateo.action'] != 'accessrequest.decision', '', if(LogAttributes['krateo.audit.decision'] != '', LogAttributes['krateo.audit.decision'], "
             "if(Body = 'access request approved', 'approved', if(Body = 'access request rejected', 'rejected', ''))))")
_OC = f"if(((ScopeName = 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit' AND LogAttributes['krateo.action'] = 'grant.deny') OR (ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit' AND {_DECISION} = 'rejected')) AND {_WRITTEN} = 'success', 'none', {_WRITTEN})"
_ACT = "LogAttributes['krateo.action']"
_AUTHN_ACTS = "'authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc'"
_AUTHN = 'github.com/krateo-platformops/authn/audit'
# ONE PASS reads both lookups (the results and group intents of an id, the sign-ins the platform already shows) in one scalar of three arrays, written out here
# independently of the chart (audit.sql.links, as test-audit-page.py's LINKS).
_PAIRED = "'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/identity-lifecycle/audit'"
# what names one change: in the controllers' scope the id AND the action (an expiry and the deletion after it share an id), else the id alone (audit.attr.changeId)
_CHANGE = f"if(ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit', concat({_RID}, '|', LogAttributes['krateo.action']), {_RID})"
_LINKS = ("(SELECT arrayConcat(a, arrayMap(x -> concat(x.1, '|', toString(x.2)), arrayFilter((x, i) -> s[i + 1].1 = x.1, s, arrayEnumerate(s)))), g, h FROM (SELECT groupArrayArray(res_ids) AS a, arraySort(arrayDistinct(groupArrayArray(res_at))) AS s, groupArrayArray(gint_ids) AS g, groupArrayArray(hidden) AS h FROM (SELECT hh, cc, groupArrayIf(rid, is_res) AS res_ids, groupArrayIf(tuple(rid, tns), is_res AND sc = 'github.com/krateo-platformops/identity-lifecycle/audit') AS res_at, groupArrayIf(rid, is_gint) AS gint_ids, groupArrayIf(tuple(tms, rr, ee), is_idp) AS idps, groupArrayIf(tms, is_authn) AS atimes, "
          "arrayMap(i -> sipHash128(i.1, hh, cc, i.2, i.3), arrayFilter(i -> arrayExists(x -> x >= i.1 - 60000 AND x <= i.1 + 600000, atimes), idps)) AS hidden FROM (SELECT tms, tns, sc, hh, cc, rr, ee, rid, "
          f"(sc = '{_IDP}' AND act = 'idp.signin' AND oc = 'success') AS is_idp, (sc = '{_AUTHN}' AND act IN ({_AUTHN_ACTS}) AND oc = 'success') AS is_authn, (sc IN ({_PAIRED}) AND ph = 'result') AS is_res, "
          f"(sc IN ({_PAIRED}) AND ph = 'intent' AND startsWith(act, 'group.')) AS is_gint FROM (SELECT {_T} AS tms, toUnixTimestamp64Nano(Timestamp) AS tns, ScopeName AS sc, {_ACT} AS act, {_OC} AS oc, {_H} AS hh, {_C} AS cc, {_R} AS rr, {_EV} AS ee, {_CHANGE} AS rid, {_PH} AS ph "
          f"FROM krateo_audit WHERE Timestamp > now() - INTERVAL 30 DAY - INTERVAL 1 MINUTE AND ((ScopeName IN ('{_IDP}', '{_AUTHN}') AND {_ACT} IN ('idp.signin', {_AUTHN_ACTS}) AND {_H} != '' AND {_C} != '') "
          f"OR (ScopeName IN ({_PAIRED}) AND {_RID} != '' AND Timestamp > now() - INTERVAL 30 DAY AND ({_PH} = 'result' OR ({_PH} = 'intent' AND startsWith({_ACT}, 'group.'))))))) GROUP BY hh, cc)))")
# Which records count (portal#1058) and the sign-in the platform already shows (test-audit-page.py's COUNTED and IDP_SHOWN).
POP = POP + (f" AND (ScopeName NOT IN ({_PAIRED}) OR {_RID} = '' OR {_PH} NOT IN ('intent', 'result') OR (if({_PH} = 'intent', {_CHANGE}, concat({_CHANGE}, '|', toString(toUnixTimestamp64Nano(Timestamp)))) NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 1))) "
             f"AND ({_PH} = 'result' OR startsWith(LogAttributes['krateo.action'], 'group.') OR {_RID} NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 2))))))")
_IDP_SHOWN = (f"(ScopeName != '{_IDP}' OR {_ACT} != 'idp.signin' OR {_OC} != 'success' OR {_H} = '' OR {_C} = '' OR "
              f"sipHash128({_T}, {_H}, {_C}, {_R}, {_EV}) NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 3))))")
POP = POP + " AND " + _IDP_SHOWN
_DK = (f"if({_RID} != '', concat({_RID}, '|', {_PH}, '|', LogAttributes['krateo.action'], '|', {_AK}), "
       f"if({_EV} != '', concat('idp|', {_R}, '|', {_EV}, '|', LogAttributes['krateo.action']), '')), if({_RID} != '' OR {_EV} != '', 0, _part_index), if({_RID} != '' OR {_EV} != '', 0, _part_offset)")
DRY = "(LogAttributes['krateo.audit.dry_run'] = 'true' OR endsWith(LogAttributes['krateo.action'], '.dryRun'))"


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        chart = os.path.join(copy, 'Chart.yaml')
        with open(chart, encoding='utf-8') as handle:
            text = handle.read().replace('CHART_VERSION', '0.0.0')
        with open(chart, 'w', encoding='utf-8') as handle:
            handle.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if d}


def jq(program, data):
    program = program.strip()
    if program.startswith('${'):
        program = program[2:-1].strip()
    out = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def template(doc, path):
    return next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path)


def ch(rows, total):
    return {'meta': [], 'rows': len(rows), 'data': [
        dict({'ts_ms': str(1764766800000 - i * 3600000), 'usr': 'admin', 'act': 'call', 'method': 'PATCH', 'res': 'builderpublishes',
              'kind': '', 'grp': 'composition.krateo.io', 'name': NAME, 'ns': NS, 'outcome': 'success', 'code': '200',
              'server': '', 'matched': str(total)}, **row) for i, row in enumerate(rows)]}


def main():
    docs = render()
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}:\n  got  {got!r}\n  want {want!r}')

    with open(os.path.join(CHART, 'templates', '_audit.tpl'), encoding='utf-8') as a, \
            open(os.path.join(ROOT, 'helm', 'audit-page', 'templates', '_audit.tpl'), encoding='utf-8') as b:
        check('_audit.tpl is audit-page\'s, byte for byte', a.read() == b.read(), True)

    ra = docs[('RESTAction', 'composition-audit')]['spec']
    stage = next(s for s in ra['api'] if s['name'] == 'records')
    check('the read is the read-only portal endpoint, and degrades',
          (stage['endpointRef']['name'], stage.get('continueOnError'), stage.get('errorKey')),
          ('clickhouse-portal-endpoint', True, 'recordsError'))
    check('the two access stages run first', [s['name'] for s in ra['api']], ['namespaces', 'allNamespaces', 'records'])

    def iterate(extra):
        return jq(stage['dependsOn']['iterator'], extra)

    base = {'name': NAME, 'namespace': NS}
    check('no grant: no call', iterate({**base, 'namespaces': nsl([]), 'allNamespaces': False}), [])
    check('a grant in another namespace: no call', iterate({**base, 'namespaces': nsl(['tenant-a']), 'allNamespaces': False}), [])
    one = iterate({**base, 'namespaces': nsl([NS]), 'allNamespaces': False})
    check('a grant in this namespace: one call', [(i['n'], i['ns']) for i in one], [(NAME, NS)])
    check('cluster-wide grant: one call', len(iterate({**base, 'namespaces': nsl([]), 'allNamespaces': True})), 1)
    for label, extra in (('a quote in the name', {'name': "x' OR '1'='1"}), ('an empty name', {'name': ''}),
                         ('an uppercase namespace', {'namespace': 'Krateo'})):
        check(f'{label}: no call', iterate({**base, **extra, 'allNamespaces': True}), [])

    path = jq(stage['path'], one[0])
    sql = urllib.parse.unquote(path.removeprefix('/?query='))
    check('the SQL, decoded', sql,
          "SELECT toUnixTimestamp64Milli(Timestamp) AS ts_ms, LogAttributes['user.name'] AS usr, LogAttributes['krateo.action'] AS act, "
          "LogAttributes['http.request.method'] AS method, LogAttributes['krateo.audit.verb'] AS verb, LogAttributes['k8s.resource.resource'] AS res, LogAttributes['k8s.resource.kind'] AS kind, "
          "LogAttributes['k8s.resource.group'] AS grp, LogAttributes['k8s.resource.name'] AS name, LogAttributes['k8s.namespace.name'] AS ns, "
          "LogAttributes['outcome'] AS outcome, LogAttributes['http.response.status_code'] AS code, LogAttributes['server.address'] AS server, "
          "count() OVER () AS matched FROM krateo_audit WHERE " + POP + " AND Timestamp > now() - INTERVAL 30 DAY AND NOT " + DRY +
          f" AND LogAttributes['k8s.namespace.name'] = '{NS}' AND ScopeName != 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit' AND Timestamp >= toDateTime64({NS_SINCE}, 9) AND LogAttributes['k8s.resource.name'] = '{NAME}' ORDER BY Timestamp DESC LIMIT 1 BY " + _DK + " LIMIT 8 FORMAT JSON")
    check('the path holds no raw space or quote', (' ' in path, "'" in path), (False, False))

    card = docs[('Card', 'card-composition-detail-audit')]
    lst = docs[('Listy', 'list-composition-detail-audit')]
    note = docs[('Paragraph', 'paragraph-composition-detail-audit-note')]

    def view(dict_):
        out = jq(ra['filter'], {**base, **dict_})
        return out, {'extra': jq(template(card, 'extraKey'), out),
                     'kids': [i['resourceRefId'] for i in jq(template(card, 'items'), out)],
                     'lines': jq(template(lst, 'dataSource'), out),
                     'footer': (jq(template(lst, 'footer'), out), jq(template(lst, 'footerNavigateTo'), out)),
                     'note': (jq(template(note, 'textKey'), out), jq(template(note, 'type'), out))}

    _, c = view({'namespaces': nsl([]), 'allNamespaces': False})
    check('no grant: said, in the header too', (c['extra'], c['kids'], c['note'][0] == 'app.compositions.detail.audit-note-not-shared'),
          ('app.compositions.detail.audit-extra-not-shared', ['paragraph-composition-detail-audit-note', 'composition-detail-ask'], True))
    # NO ANSWER IS NOT A NO: access stages that FAILED (or never answered) are "could not be read", never "not shared with you"; the explicit
    # no from the apiserver (a 403 or a 404 on a stage) is still "not shared", so these cases tell the two apart.
    failed_note = ('app.compositions.detail.audit-extra-failed', ['paragraph-composition-detail-audit-note'], ('app.compositions.detail.audit-note-failed', 'warning'))
    for label, extra in (('the namespaces stage failed', {'allNamespaces': False, 'namespacesError': [{'code': 500}]}),
                         ('the cluster-scope check failed', {'namespaces': [], 'allNamespacesError': [{'code': 500}]}),
                         ('both stages gave nothing and no error', {})):
        _, c = view(extra)
        check(f'{label}: the failed note', (c['extra'], c['kids'], c['note']), failed_note)
    for label, extra in (('a 403 on the namespaces stage', {'allNamespaces': False, 'namespacesError': [{'code': 403}]}),
                         ('a 404 on the cluster-scope check', {'namespaces': [], 'allNamespacesError': [{'code': 404}]})):
        _, c = view(extra)
        check(f'{label} is an answer: still not shared', c['extra'], 'app.compositions.detail.audit-extra-not-shared')
    _, c = view({'namespaces': nsl([NS]), 'allNamespaces': False, 'recordsError': ['connection refused']})
    check('ClickHouse failed: a warning, not an empty month', (c['extra'], c['note']),
          ('app.compositions.detail.audit-extra-failed', ('app.compositions.detail.audit-note-failed', 'warning')))
    _, c = view({'namespaces': nsl([NS]), 'allNamespaces': False})
    check('called, no answer and no error: could not be read', c['extra'], 'app.compositions.detail.audit-extra-failed')
    _, c = view({'namespaces': nsl([NS]), 'allNamespaces': False, 'records': ch([], 0)})
    check('an empty month: said', (c['extra'], c['kids'], c['note']),
          ('app.compositions.detail.audit-extra-window', ['paragraph-composition-detail-audit-note'], ('app.compositions.detail.audit-note-empty', 'secondary')))

    rows = ch([{}, {'method': 'DELETE', 'outcome': 'denied', 'code': '403', 'usr': 'cyberjoker'}, {'method': 'POST', 'usr': ''}], 12)
    out, c = view({'namespaces': nsl([NS]), 'allNamespaces': False, 'records': rows})
    check('three of twelve: the list, then See all', (c['extra'], c['kids'], len(c['lines']), c['footer']),
          ('app.compositions.detail.audit-extra-window', ['list-composition-detail-audit'], 3,
           ('See all 12 in Audit →', f'/audit?range=30d&auditNamespace={NS}&q={NAME}')))
    check('a line: what, then who and when (UTC)', (c['lines'][0]['what'], c['lines'][0]['who']), ('Update', 'admin · 2025-12-03 13:00:00 UTC'))
    check('a refused change carries how it ended as an orange tag', (c['lines'][1]['what'], c['lines'][1]['state'], c['lines'][1]['tone']), ('Delete', 'denied · 403', 'denied'))
    check('a change that went through has no tag', c['lines'][0]['state'], '')
    check('a controller\'s change', c['lines'][2]['who'].startswith('no user (controller) · '), True)
    check('a line opens /audit on that change', [l['href'] for l in c['lines']],
          [f'/audit?range=30d&auditNamespace={NS}&q={NAME}&auditUser=admin',
           f'/audit?range=30d&auditNamespace={NS}&q={NAME}&auditUser=cyberjoker',
           f'/audit?range=30d&auditNamespace={NS}&q={NAME}&auditUser=%28none%29'])
    check('every line is a link, coloured only when it went wrong',
          (lst['spec']['widgetData']['itemTemplate']['navigateTo'], lst['spec']['widgetData']['itemTemplate']['secondaryTextAsTag'], lst['spec']['widgetData']['itemTemplate']['color']['map']),
          ('{href}', True, {'failure': 'red', 'denied': 'orange'}))
    _, c = view({'namespaces': nsl([NS]), 'allNamespaces': False, 'records': ch([{}, {}], 2)})
    check('all of the month shown: no See all', c['footer'][0], '')

    tab = docs[('Flex', 'composition-detail-activity')]['spec']['widgetData']['items']
    check('the activity drawer: Reconcile activity, then Audit (the events are the page\'s Recent events card)', [i['resourceRefId'] for i in tab],
          ['card-composition-detail-reconcile', 'card-composition-detail-audit'])
    link = docs[('Button', 'composition-detail-history-link')]['spec']
    ev = docs[('Listy', 'list-composition-detail-events')]['spec']
    evrows = jq(ev['widgetDataTemplate'][0]['expression'].replace('${', '', 1).rsplit('}', 1)[0], {'list': [{'reason': 'Created', 'type': 'Normal', 'message': 'm', 'involvedObject': {'kind': 'Deployment', 'name': 'web'}, 'lastTimestamp': '2026-12-03T10:00:00Z'}]})
    check('Recent events: the time is on the right of the row as a browser-written token, not a line beneath', (ev['widgetData']['itemTemplate']['secondaryText'], 'subSecondaryText' in ev['widgetData']['itemTemplate'], evrows[0]['when'], evrows[0]['detail']), ('{when}', False, '{ago:2026-12-03T10:00:00Z}', 'm'))
    check('Resources card has no help icon in its title', 'tooltip' in docs[('Card', 'card-composition-detail-relations')]['spec']['widgetData'], False)
    check('Recent events links to the activity drawer', ([i['resourceRefId'] for i in docs[('Card', 'card-composition-detail-events')]['spec']['widgetData']['footer']], link['widgetData']['actions']['openDrawer'][0]['resourceRefId']),
          (['composition-detail-history-link'], 'history'))

    print(f'composition audit: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
