#!/usr/bin/env python3
"""The Compositions page does not offer a Create composition that opens a picker with nothing in it (portal walk, 28 Dec).

A person with no blueprint shared with them, or with a right to create in no namespace, saw TWO usable filled "Create composition" buttons on /compositions (the
header's, the shell's, and the empty state's), both opening an empty picker. The page's own button now reads the same createable-blueprints the picker reads, as the
Dashboard's does, and is locked, with the reason on hover and focus, on the two answers that say the caller may create from nothing: `denied` (may list no blueprint) and
`noNamespace` (blueprints ready, a right to create in no namespace). With no answer (the read failed, the marker of a failed apiRef) or any other answer (a blueprint to
create from, none installed yet, still being prepared) it stays usable: the picker says what it finds. The header and the empty state read the one button.
Uses helm and jq. Exit code = failures."""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import tempfile

import _jqprog
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NS = 'krateo-system'
fails = []


def check(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        c = os.path.join(tmp, 'c')
        subprocess.run(['cp', '-r', os.path.join(ROOT, 'helm', chart), c], check=True)
        meta = os.path.join(c, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.0-test').replace('APP_VERSION', '0.0.0-test').replace('SOURCE_REF', '0.0.0-test')
        with open(meta, 'w') as f:
            f.write(text)
        out = subprocess.run(['helm', 'template', 't', c, '--namespace', NS, '--set', f'namespace={NS}', '--set', 'readerGroups={admins}'], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict) and d.get('metadata')}


def jq(prog, data):
    p = subprocess.run(_jqprog.argv('jq', prog), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise AssertionError(p.stderr.strip()[:500])
    return json.loads(p.stdout)


def main():
    docs = render('compositions-page')
    btn = docs[('Button', 'compositions-create')]['spec']
    tpl = next((t for t in btn.get('widgetDataTemplate', []) if t['forPath'] == 'disabled'), None)
    check('the button locks itself from the createable-blueprints read', (btn.get('apiRef') or {}).get('name'), 'createable-blueprints')
    check('a failed apiRef is answered by the template, not by an error page', docs[('Button', 'compositions-create')]['metadata']['annotations'].get('krateo.io/api-ref-on-error'), 'template')
    if tpl is None:
        fails.append('no `disabled` template on the button')
    else:
        e = tpl['expression'].strip()
        locked = lambda out: jq(e[2:-1], out)  # noqa: E731
        check('may list no blueprint (denied): locked', locked({'readFailed': False, 'denied': True, 'none': False, 'noNamespace': False, 'total': 0}), True)
        check('blueprints ready but no namespace to create in: locked', locked({'readFailed': False, 'denied': False, 'none': False, 'noNamespace': True, 'total': 0}), True)
        check('a blueprint to create from: usable', locked({'readFailed': False, 'denied': False, 'none': False, 'noNamespace': False, 'total': 1}), False)
        check('no blueprint installed yet: usable (the picker says so)', locked({'readFailed': False, 'denied': False, 'none': True, 'noNamespace': False, 'total': 0}), False)
        check('the list could not be read: usable', locked({'readFailed': True, 'denied': True}), False)
        check('no answer, and the marker of a failed apiRef: usable', [locked(m) for m in ({}, {'error': 'x', 'code': 500})], [False, False])
    wd = btn['widgetData']
    check('the reason is by key, with its English beside it', (wd.get('disabledReason'), wd.get('disabledReasonKey')), ('No blueprints are shared with you yet. Ask an administrator for access.', 'app.compositions.picker.none-shared'))
    rk = next(t for t in btn['widgetDataTemplate'] if t['forPath'] == 'disabledReasonKey')['expression'].strip()
    check('the reason says what is true: no namespace to create in, else (may list none) none shared with the caller', [jq(rk[2:-1], {'noNamespace': True}), jq(rk[2:-1], {'denied': True})],
          ['app.compositions.picker.no-namespace', 'app.compositions.picker.none-shared'])
    head = docs[('PageHeader', 'compositions-page-header')]['spec']
    check('the header offers Ask Agentiko and the page\'s own Create', [i['resourceRefId'] for i in head['widgetData']['items']], ['compositions-ask-agentiko', 'compositions-create'])
    check('the header ref points at this chart\'s button', sorted((r['id'], r['name'], r['namespace']) for r in head['resourcesRefs']['items']),
          [('compositions-ask-agentiko', 'compositions-ask-agentiko', NS), ('compositions-create', 'compositions-create', NS)])
    empty = docs[('Flex', 'compositions-empty-actions')]['spec']
    check('the empty state reads the same button', [i['resourceRefId'] for i in empty['widgetData']['items']], ['compositions-create'])
    for x in fails:
        print('FAIL', x)
    print('ok' if not fails else f'{len(fails)} failure(s)')
    return len(fails)


if __name__ == '__main__':
    raise SystemExit(1 if main() else 0)
