#!/usr/bin/env python3
"""The create form reads the rule back in words, and the list offers "Your drafts (n)" (ALR-3).

Two things the Alerts audit asked for: the create form restates what is being built ("Fires when <where> has more than 5, checked
every 5m") as the person types (Form.preview, frontend #1169), and "Save draft" has a visible home on the list (frontend #1170: a
Button that counts the form's drafts, which live in the BROWSER's storage under the form's `__owner` key, and is not drawn at 0).

Checked over the chart as rendered:
  1. THE PREVIEW is on the create form, keyed, and uses only the form's own fields (where, thresholdType, threshold, interval);
     its comparison words are the detail page's (alert-detail's "Fires when"), for every thresholdType the detail page knows, so
     the form and the page never say two things about one rule.
  2. THE DRAFTS BUTTON counts the key the form saves under: the Button's owner expression equals alert-formdef's initialValues.__owner
     for the same username (also an odd one, and none), the Button declares identityContext username and reads it, and sits in the
     header before New alert.
ALERTS_CHART=<origin/main's chart> is the control: it fails there.

Uses `helm` and `jq`. Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import itertools
import json
import os
import re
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
    """(verb, group, resource, namespace, name) a probe asks about, its payload rendered for `item`."""
    step = next((s for s in ra['spec']['api'] if s['name'] == name), None)
    if step is None:
        return None
    body = jq(template(step['payload']) + ' | fromjson', item)
    a = body['spec']['resourceAttributes']
    return (a['verb'], a['group'], a['resource'], a.get('namespace'), a.get('name'))




def main():
    docs = render()
    f = []

    # 1. The preview.
    form = get(docs, 'Form', 'alert-create')['spec']['widgetData']
    prev = form.get('preview') or {}
    text = prev.get('sentence', '')
    if not text or prev.get('catalogKey') != 'app.alerts.create.preview':
        f.append(f'the create form has no keyed preview: {prev}')
    # every argument name: a plain {x} or the head of a select ({x, select, ...})
    fields = set(re.findall(r'\{(\w+)(?:\}|,)', text)) - {'value'}  # `value` is a select branch's own word
    if not fields <= {'where', 'thresholdType', 'threshold', '__watch__', '__metric_name__', 'aggregation', 'interval_duration'}:
        f.append(f'the preview names fields the form does not have: {sorted(fields)}')
    detail = get(docs, 'RESTAction', 'alert-detail')['spec']['filter']
    m = re.search(r'\(\{ (above: "at least ".*?)\}\[\$tt\]\)', detail, re.S)
    words = dict(re.findall(r'(\w+): "([^"]*?) ?"', m.group(1))) if m else {}
    if len(words) < 6:
        f.append(f'could not read the detail page\'s comparison words: {words}')
    sel = dict(re.findall(r'(\w+) \{([a-z ]+?) \{\w+\}', text.split('thresholdType, select,', 1)[1])) if 'thresholdType, select,' in text else {}
    for tt, w in words.items():
        if sel.get(tt) != w:
            f.append(f'preview says {sel.get(tt)!r} for {tt}, the detail page says {w!r}')

    # 2. The drafts Button.
    formdef = get(docs, 'RESTAction', 'alert-formdef')['spec']['filter']
    b = get(docs, 'Button', 'alerts-drafts')['spec']
    t = {x['forPath']: template(x['expression']) for x in b.get('widgetDataTemplate') or []}
    for user in ('ada', 'ada@example.com', 'CN=Ada Admin/O=x', None):
        data = {} if user is None else {'username': user}
        got = jq('{ o: ' + (t.get('drafts.owner') or 'null') + ' }', data).get('o')
        want = jq(formdef, dict({'crd': {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object'}}}}}]}}}, **data)).get('initialValues', {}).get('__owner')
        if got != want or not got:
            f.append(f'drafts owner for {user!r}: {got!r}, the form saves under {want!r}')
    if b.get('identityContext') != ['username'] or b.get('apiRef'):
        f.append(f'drafts Button: identityContext {b.get("identityContext")}, apiRef {b.get("apiRef")} (the key is a name: it needs no read)')
    d = b['widgetData'].get('drafts') or {}
    if d.get('catalogKey') != 'app.alerts.header.drafts' or '{count}' not in d.get('label', ''):
        f.append(f'drafts Button: drafts {d}')
    header = [i['resourceRefId'] for i in get(docs, 'PageHeader', 'alerts-page-header')['spec']['widgetData']['items']]
    if header[-2:] != ['alerts-drafts', 'alerts-new']:
        f.append(f'header items: {header}')

    # 3. The form's own words and order: the first answer (what to watch) before the condition, the condition on one row, the namespace after it;
    # every visible field keyed, the comparison in words; the payload follows the first answer and never carries the UI-only keys.
    crd = {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'required': ['interval', 'threshold', 'thresholdType'], 'properties': {
        'where': {'type': 'string', 'description': 'technical text'}, 'aggregation': {'type': 'string', 'enum': ['avg', 'max']},
        'thresholdType': {'type': 'string', 'default': 'above', 'enum': ['above', 'below', 'above_exclusive', 'between']}, 'threshold': {'type': 'number', 'description': 'technical text'},
        'interval': {'type': 'string', 'default': '5m', 'enum': ['1m', '5m']}, 'ratio': {'type': 'object'}, 'labels': {'type': 'object'}}}}}}}]}}
    schema = json.loads(jq(formdef, {'crd': crd, 'namespaces': ['a', 'b']})['stringSchema'])
    order = list(schema['properties'])
    # The approved frame's order: the name, where it is created, what to watch, how often, then the condition (displayName, when the CRD has it, follows the namespace).
    if order[:9] != ['__alert_name__', '__alert_namespace__', '__watch__', 'where', '__metric_name__', 'aggregation', 'interval', 'thresholdType', 'threshold']:
        f.append(f'the form order: {order}')
    unkeyed = [k for k, v in schema['properties'].items() if not v.get('titleKey') or not v.get('descriptionKey') or 'technical text' in v.get('description', '')]
    if unkeyed:
        f.append(f'fields without their own keyed title and help: {unkeyed}')
    if 'ratio' in order or 'labels' in order:
        f.append('ratio and labels are not offered on the create form')
    if schema['properties']['thresholdType']['enum'] != ['above', 'above_exclusive', 'below']:
        f.append(f'the comparisons: {schema["properties"]["thresholdType"]["enum"]}')
    layout = [r['fields'] for r in form['fieldLayout']]
    if [x for r in layout for x in r].index('thresholdType') < [x for r in layout for x in r].index('where') or ['thresholdType', 'threshold'] not in layout or [x for r in layout for x in r].index('interval') > [x for r in layout for x in r].index('thresholdType') or [x for r in layout for x in r][:3] != ['__alert_name__', '__alert_namespace__', 'displayName']:
        f.append(f'the condition is not one row after what to watch: {layout}')
    payload = next(o['value'] for o in form['actions']['rest'][0]['payloadToOverride'] if o['name'] == 'spec')
    prog = template(payload)
    logs = jq(prog, {'json': {'__alert_name__': 'n', '__alert_namespace__': 'ns', '__watch__': 'logs', 'where': "ServiceName = 'x'", '__metric_name__': 'stale', 'aggregation': 'avg', 'threshold': 5}})
    metric = jq(prog, {'json': {'__alert_name__': 'n', '__alert_namespace__': 'ns', '__watch__': 'metric', '__metric_name__': 'cpu', 'where': 'stale', 'aggregation': 'avg', 'threshold': 5}})
    if logs != {'where': "ServiceName = 'x'", 'threshold': 5}:
        f.append(f'a log alert posts: {logs}')
    if metric != {'metricRef': {'name': 'cpu'}, 'aggregation': 'avg', 'threshold': 5}:
        f.append(f'a metric alert posts: {metric}')

    # A service picked on the empty list opens this form with its predicate filled in (?service=); the list's items go there.
    base = {'crd': crd, 'namespaces': ['a']}
    got = jq(formdef, dict(base, service='checkout-api'))['initialValues']
    if got.get('where') != "ServiceName = 'checkout-api'":
        f.append(f'a picked service does not fill where: {got}')
    for odd in ("it's", 'a b', '', None):
        iv = jq(formdef, dict(base, **({} if odd is None else {'service': odd})))['initialValues']
        if 'where' in iv:
            f.append(f'service {odd!r} filled where: {iv}')
    names = get(docs, 'Listy', 'alerts-empty-service-names')['spec']['widgetData']['itemTemplate']
    if names.get('navigateTo') != '/alerts/new?service={name}':
        f.append(f'the services do not open the form with the service: {names.get("navigateTo")!r}')
    page = get(docs, 'Flex', 'page-alert-create')
    if page['metadata']['annotations'].get('krateo.io/filter-keys') != 'service':
        f.append('the create page does not pass ?service= to its widgets')

    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: the form reads the rule back in the detail page\'s words; the drafts Button counts the form\'s own key ({len(f)} failure(s))')
    return min(len(f), 125)


if __name__ == '__main__':
    sys.exit(main())
