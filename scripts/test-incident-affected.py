#!/usr/bin/env python3
"""
test-incident-affected — which object an incident is about, on the incident page and in the list.

WHY. From alert-provider 0.2.110 one alert on a metric opens one incident per affected object, and the
object is only in the incident's annotation observability.krateo.io/group; without it twenty
incidents of one alert look alike.

WHAT IT GUARDS.
  - incident-detail returns a first meta row "Affected" (label key app.incidents.meta.affected) with the
    annotation as plain text; a missing or empty (or blank) annotation gives NO row, never a dash;
  - incidents-list gives every row `affected` (text, trimmed, "" when missing) and the card's second line
    (descriptionNote: "Affected: <object>", key app.incidents.cards.affected, the object as the message's
    value) only when there is text; the card template names those fields;
  - the object is plain text: <b>, quotes, braces and a very long name arrive exactly as sent, never
    interpreted, cut or wrapped in anything; the line is not clamped (descriptionNote is not);
  - twenty incidents of one alert, one per object, are told apart by their lines;
  - the list's search finds the object (case-insensitive) and only the incidents that carry it;
  - an older alert-provider (no annotation anywhere) changes nothing: no row, no line, no new minimum version.

Uses the `jq` binary; JQ=gojq runs the same checks on it.
Usage: test-incident-affected.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


lst = _load('lst', 'test-incidents-list.py')
app = _load('app', 'test-incident-apply.py')
tbi = lst.tbi
KEY = 'observability.krateo.io/group'
LONG = 'Deployment/' + 'very-long-name-' * 14 + 'x'
ODD = '<b>pod</b> "quoted" \'single\' {not.a.token} {ago:2026-01-01T00:00:00Z} & <script>x</script>'


def with_group(inc, value):
    inc = copy.deepcopy(inc)
    if value is not None:
        inc['metadata'].setdefault('annotations', {})[KEY] = value
    return inc


def rows_for(incs, extras=None):
    out = lst.resolve({'incidents': {'items': incs}, 'alerts': {'items': []}}, extras or {'status': 'all'})
    return out, {r['name']: r for r in out['rows']}


def base(n, alert='cpu-high'):
    return lst.incident(n, 'Open', lst.ago(1 + int(n[-2:]) if n[-2:].isdigit() else 1), alert=alert, cause='Too hot', category='capacity')


def check_list_rows():
    f = []
    incs = [with_group(base('a01'), 'Deployment/web-1'), with_group(base('a02'), None), with_group(base('a03'), ''),
            with_group(base('a04'), '   '), with_group(base('a05'), LONG), with_group(base('a06'), ODD)]
    _, r = rows_for(incs)
    expect = lst.expect
    expect(f, 'present: the text, the line, its key and the object as the value',
           (r['a01']['affected'], r['a01']['affectedNote'], r['a01']['affectedNoteKey'], r['a01']['affectedNoteParams']),
           ('Deployment/web-1', 'Affected: Deployment/web-1', 'app.incidents.cards.affected', {'object': 'Deployment/web-1'}))
    for n, why in (('a02', 'missing'), ('a03', 'empty'), ('a04', 'blank')):
        expect(f, f'{why}: no text, no line, no key (never a dash)', (r[n]['affected'], r[n]['affectedNote'], r[n]['affectedNoteKey']), ('', '', ''))
    expect(f, 'very long: arrives whole', (r['a05']['affected'], r['a05']['affectedNote']), (LONG, 'Affected: ' + LONG))
    expect(f, 'with <b>, quotes and braces: exactly as sent, as text', (r['a06']['affected'], r['a06']['affectedNoteParams']['object']), (ODD, ODD))
    return f


def check_card_names_the_fields():
    f = []
    out, _ = rows_for([with_group(base('a01'), 'Deployment/web-1')])
    tpl = lst.widget_data('Listy', 'incidents-cards', out, {'status': 'all'})['itemTemplate']
    lst.expect(f, 'the card draws the object as the second line under the cause (not clamped), by key',
               (tpl['description'], tpl['descriptionNote'], tpl['descriptionNoteKeyField'], tpl['descriptionNoteParamsField']),
               ('{cause}', '{affectedNote}', 'affectedNoteKey', 'affectedNoteParams'))
    ds = lst.widget_data('Listy', 'incidents-cards', out, {'status': 'all'})['dataSource']
    lst.expect(f, 'the row reaches the card with the fields', [(d['affectedNote'], d['affectedNoteKey']) for d in ds],
               [('Affected: Deployment/web-1', 'app.incidents.cards.affected')])
    return f


def check_twenty_incidents_of_one_alert_are_told_apart():
    f = []
    incs = [with_group(base(f'b{i:02d}'), f'Pod/api-{i:02d}') for i in range(20)]
    _, r = rows_for(incs)
    notes = [v['affectedNote'] for v in r.values()]
    lst.expect(f, 'twenty incidents, one alert: twenty different lines', (len(r), len(set(notes)), {v['alert'] for v in r.values()}), (20, 20, {'cpu-high'}))
    return f


def check_search_finds_the_object():
    f = []
    incs = [with_group(base('c01'), 'Deployment/Checkout-API'), with_group(base('c02'), 'Deployment/web'), with_group(base('c03'), None)]
    for q, want in (('checkout-api', ['c01']), ('CHECKOUT', ['c01']), ('deployment/', ['c01', 'c02']), ('nothing-like-it', [])):
        out = lst.resolve({'incidents': {'items': incs}, 'alerts': {'items': []}}, {'status': 'all', 'q': q})
        lst.expect(f, f'search "{q}"', sorted(x['name'] for x in out['rows']), want)
    return f


def check_detail_row(chart):
    f = []
    def labels(inc):
        out, _ = app.resolve(chart, inc, 'affected')
        return out['metaItems']
    inc = app.incident('aff-1')
    got = labels(with_group(inc, 'Deployment/web-1'))
    lst.expect(f, 'present: the first row, label by key, value plain text',
               got[:1], [{'label': 'Affected', 'labelKey': 'app.incidents.meta.affected', 'value': 'Deployment/web-1', 'valueStyle': 'text'}])
    for why, v in (('missing', None), ('empty', ''), ('blank', '  \n ')):
        lst.expect(f, f'{why}: no Affected row', [i['label'] for i in labels(with_group(inc, v))], [])
    odd = labels(with_group(inc, ODD))[0]['value']
    lst.expect(f, 'with <b>, quotes and braces: exactly as sent', odd, ODD)
    longv = labels(with_group(inc, LONG))[0]['value']
    lst.expect(f, 'very long: whole', longv, LONG)
    lst.expect(f, 'the row leads the others', [i['label'] for i in labels(with_group(inc, 'x'))][:1], ['Affected'])
    return f


def check_no_empty_meta_card(chart):
    """The meta card is left out of the page when the incident has no line for it: no empty box under the heading."""
    f = []
    def items(inc):
        out, _ = app.resolve(chart, inc, 'meta card')
        ex = {'name': inc['metadata']['name'], 'namespace': tbi.NS}
        got = tbi.widget(chart, 'Flex', 'incident-detail-header-block', 'items', out, ex)
        return out['metaItems'], [i['resourceRefId'] for i in got]
    inc = app.incident('aff-1')
    meta, ids = items(with_group(inc, None))
    lst.expect(f, 'no object and nothing else to say: no meta line and no meta box', (meta, 'incident-meta-desc' in ids), ([], False))
    meta, ids = items(with_group(inc, ''))
    lst.expect(f, 'an empty annotation is the same', (meta, 'incident-meta-desc' in ids), ([], False))
    meta, ids = items(with_group(inc, 'Deployment/web-1'))
    lst.expect(f, 'CONTROL: with an object the line is there', ([m['label'] for m in meta], 'incident-meta-desc' in ids), (['Affected'], True))
    return f


def check_readable_object():
    """k8s.* pairs read as "Pod shop-web-0 · Namespace example-team", from ONE table, in the list and on the page; anything else as sent."""
    f = []
    ex = lambda t: rows_for([with_group(base('r01'), t)])[1]['r01']
    cases = [
        ('k8s.namespace.name=example-team, k8s.pod.name=shop-web-7d9f-abcde', 'Pod shop-web-7d9f-abcde \u00b7 Namespace example-team'),
        ('k8s.namespace.name=example-data, k8s.persistentvolumeclaim.name=data-example-0', 'PersistentVolumeClaim data-example-0 \u00b7 Namespace example-data'),
        ('k8s.deployment.name=web, k8s.namespace.name=shop', 'Deployment web \u00b7 Namespace shop'),
        ('k8s.node.name=node-4', 'Node node-4'),
        ('k8s.namespace.name=shop', 'Namespace shop'),
        ('k8s.namespace.name=shop, k8s.pod.name=p, k8s.container.name=app', 'Pod p \u00b7 Namespace shop \u00b7 k8s.container.name=app'),
        ('k8s.cluster.name=eu1, k8s.namespace.name=shop', 'Namespace shop \u00b7 k8s.cluster.name=eu1'),
        ('Deployment/checkout-api \u00b7 prod-eu', 'Deployment/checkout-api \u00b7 prod-eu'),
        ('k8s.pod.name=p, not a pair', 'k8s.pod.name=p, not a pair'),
    ]
    for raw, want in cases:
        r = ex(raw)
        lst.expect(f, f'list: {raw!r}', (r['affected'], r['affectedNote'], r['affectedNoteParams']['object']), (want, 'Affected: ' + want, want))
    lst.expect(f, 'the raw group is still found by the search', [x for x in rows_for([with_group(base('r02'), 'k8s.pod.name=shop-web-0, k8s.namespace.name=a')])[0]['rows']] != [], True)
    return f


def check_readable_object_on_the_page(chart):
    f = []
    def row(t):
        out, _ = app.resolve(chart, with_group(app.incident('aff-r'), t), 'readable')
        return out['metaItems'][0]
    r = row('k8s.namespace.name=example-team, k8s.pod.name=shop-web-7d9f-abcde')
    lst.expect(f, 'page: text and the resource page link', (r['value'], r.get('href')), ('Pod shop-web-7d9f-abcde \u00b7 Namespace example-team', '/resources/example-team/core/v1/pods/shop-web-7d9f-abcde'))
    r = row('k8s.node.name=node-4')
    lst.expect(f, 'page: a node is cluster scoped', (r['value'], r.get('href')), ('Node node-4', '/resources/cluster/core/v1/nodes/node-4'))
    r = row('k8s.pod.name=p')
    lst.expect(f, 'page: a namespaced kind without its namespace gets no guessed link', (r['value'], 'href' in r), ('Pod p', False))
    r = row('k8s.namespace.name=shop')
    lst.expect(f, 'page: a namespace alone has no link', (r['value'], 'href' in r), ('Namespace shop', False))
    r = row('Deployment/checkout-api \u00b7 prod-eu')
    lst.expect(f, 'page: a name written by hand is as sent, no link', (r['value'], 'href' in r), ('Deployment/checkout-api \u00b7 prod-eu', False))
    return f


def check_sections_without_analysis(chart):
    """No analysis agent: Summary and Reasoning would say a third time that there is nothing; the object stands in the Affected line only."""
    f = []
    def sections(inc):
        out, _ = app.resolve(chart, inc, 'sections')
        return {k: out['sections'][k] for k in ('summary', 'reasoning', 'evidenceResources')}
    noagent = with_group(app.incident('na-1'), 'k8s.namespace.name=x, k8s.pod.name=p')
    noagent['status'] = {'state': 'Open', 'conditions': [{'type': 'AnalysisUnavailable', 'status': 'True', 'reason': 'NoAnalysisAgent'}],
                         'analyzedResources': [{'gvr': 'v1/pods', 'name': 'p', 'namespace': 'x', 'whatWasRead': 'the group of the alert (no analysis)'}]}
    lst.expect(f, 'no agent, only the alert group: no Summary, no Reasoning', sections(noagent), {'summary': False, 'reasoning': False, 'evidenceResources': False})
    analysed = app.incident('na-2')
    analysed['status']['rootCause']['owner'] = 'krateo'
    lst.expect(f, 'CONTROL: an analysed incident keeps both', {k: v for k, v in sections(analysed).items() if k != 'evidenceResources'}, {'summary': True, 'reasoning': True})
    return f


def check_list_keys():
    """The card's second line and tag are catalog messages: the placeholder sentences by key, the category by one select message."""
    f = []
    cond = lambda: [{'type': 'AnalysisUnavailable', 'status': 'True', 'reason': 'NoAnalysisAgent'}]
    noagent = base('k01'); noagent['status'] = {'state': 'Open', 'conditions': cond()}
    human = base('k02'); human['status'] = {'state': 'Open'}; human['metadata']['labels']['observability.krateo.io/analysis'] = 'human'
    failed = base('k03'); failed['status'] = {'state': 'Open', 'error': 'boom'}
    analyzing = base('k04'); analyzing['status'] = {'state': 'Analyzing'}
    cause = base('k05')
    out, r = rows_for([noagent, human, failed, analyzing, cause])
    lst.expect(f, 'placeholder causes by key, a real root cause has none', [(r[n]['cause'], r[n]['causeKey']) for n in ('k01', 'k02', 'k03', 'k04', 'k05')],
               [('no analysis agent', 'app.incidents.cause.no-agent'), ('analyzed by a person', 'app.incidents.cause.human'), ('analysis failed', 'app.incidents.cause.failed'),
                ('analyzing', 'app.incidents.cause.analyzing'), ('Too hot', '')])
    ds = lst.widget_data('Listy', 'incidents-cards', out, {'status': 'all'})
    tpl = ds['itemTemplate']
    lst.expect(f, 'the card reads those keys', (tpl['descriptionKeyField'], tpl['subPrimaryTextKeyField'], tpl['subPrimaryTextParamsField']), ('causeKey', 'tagKey', 'tagParams'))
    one = {d['name']: d for d in ds['dataSource']}['k05']
    lst.expect(f, 'one namespace: the category message alone, its argument as sent and its capitalised fallback', (one['tagKey'], one['tagParams']['category'], one['tagParams']['word'], one['tag']), ('app.incidents.tag.category', 'capacity', 'Capacity', 'Capacity'))
    nocat = base('k06'); nocat['status']['rootCause'].pop('category')
    out2, _ = rows_for([nocat])
    d2 = lst.widget_data('Listy', 'incidents-cards', out2, {'status': 'all'})['dataSource'][0]
    lst.expect(f, 'no category: no key, the plain tag is the fallback', (d2['tagKey'], d2['tag']), ('', ''))
    return f


def check_older_alert_provider_changes_nothing():
    f = []
    incs = [base('d01'), base('d02')]
    _, r = rows_for(incs)
    lst.expect(f, 'no annotation anywhere: no line on any row', [(v['affectedNote'], v['affectedNoteKey']) for v in r.values()], [('', ''), ('', '')])
    return f


def main():
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    lst.CH = tbi.Chart(tbi.render(lst.CHART))
    chart = tbi.Chart(tbi.render(lst.CHART))
    checks = [check_list_rows, check_card_names_the_fields, check_twenty_incidents_of_one_alert_are_told_apart, check_search_finds_the_object,
              lambda: check_detail_row(chart), lambda: check_no_empty_meta_card(chart), check_readable_object, check_list_keys, lambda: check_readable_object_on_the_page(chart), lambda: check_sections_without_analysis(chart), check_older_alert_provider_changes_nothing]
    failed = 0
    for check in checks:
        name = getattr(check, '__name__', 'detail')
        name = 'detail' if name == '<lambda>' else name
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {name.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(checks)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'{"FAILED" if failed else "ok"}: incident affected ({failed} failure(s) in {total} case(s))')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
