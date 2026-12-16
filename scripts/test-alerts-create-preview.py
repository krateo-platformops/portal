#!/usr/bin/env python3
"""The create form reads the rule back in words, and the list offers "Your drafts (n)" (ALR-3).

Two things the Alerts audit asked for: the create form restates what is being built ("Fires when <where> has more than 5, checked
every 5m") as the person types (Form.preview, frontend #1169), and "Save draft" has a visible home on the list (frontend #1170: a
Button that counts the form's drafts, which live in the BROWSER's storage under the form's `__owner` key, and is not drawn at 0).

Checked over the chart as rendered:
  1. THE PREVIEW is on the create form, keyed, and uses only the form's own fields (where, thresholdType, threshold, interval);
     its comparison words are the detail page's (alert-detail's "Fires when"), for every thresholdType the detail page knows, so
     the form and the page never say two things about one rule.
  2. THE DRAFTS BUTTON counts the key the form saves under: alert-draft-owner's draftOwner equals alert-formdef's initialValues.__owner
     for the same username (also an odd one, and none), the Button declares identityContext username and reads it, and sits in the
     header before New alert.
ALERTS_CHART=<origin/main's chart> is the control: it fails there.

Uses `helm` and `jq`. Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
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
    proc = subprocess.run(['jq', '-c', program], input=json.dumps(data), capture_output=True, text=True)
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
    fields = set(re.findall(r'\{(\w+)(?:\}|,)', text)) - {'spans'}  # `spans` is a select branch's own word
    if not fields <= {'where', 'thresholdType', 'threshold', 'thresholdMax', 'source', 'interval_duration'}:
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
    ra = get(docs, 'RESTAction', 'alert-draft-owner')['spec']['filter']
    formdef = get(docs, 'RESTAction', 'alert-formdef')['spec']['filter']
    for user in ('ada', 'ada@example.com', 'CN=Ada Admin/O=x', None):
        data = {} if user is None else {'username': user}
        got = jq(ra, data).get('draftOwner')
        want = jq(formdef, dict({'crd': {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object'}}}}}]}}}, **data)).get('initialValues', {}).get('__owner')
        if got != want or not got:
            f.append(f'draftOwner for {user!r}: {got!r}, the form saves under {want!r}')
    b = get(docs, 'Button', 'alerts-drafts')['spec']
    if b.get('identityContext') != ['username'] or b.get('apiRef', {}).get('name') != 'alert-draft-owner':
        f.append(f'drafts Button: identityContext {b.get("identityContext")}, apiRef {b.get("apiRef")}')
    t = {x['forPath']: template(x['expression']) for x in b.get('widgetDataTemplate') or []}
    d = b['widgetData'].get('drafts') or {}
    if (t.get('drafts.owner') or '').strip() != '.draftOwner' or d.get('catalogKey') != 'app.alerts.header.drafts' or '{count}' not in d.get('label', ''):
        f.append(f'drafts Button: owner {t.get("drafts.owner")!r}, drafts {d}')
    header = [i['resourceRefId'] for i in get(docs, 'PageHeader', 'alerts-page-header')['spec']['widgetData']['items']]
    if header[-2:] != ['alerts-drafts', 'alerts-new']:
        f.append(f'header items: {header}')

    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: the form reads the rule back in the detail page\'s words; the drafts Button counts the form\'s own key ({len(f)} failure(s))')
    return min(len(f), 125)


if __name__ == '__main__':
    sys.exit(main())
