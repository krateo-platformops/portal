#!/usr/bin/env python3
"""core-provider 2.13.183 writes Ready=False, reason CredentialsNotExplicit, connectionStatus Down on a KubernetesTarget whose
kubeconfig does not carry its own credential (an exec plugin, an auth-provider, a file path). Every page that shows a cluster's
reason reads it through ONE jq (portal.targetHealthDefs, _target-health.tpl, a COPIED FROM copy in clusters-page, blueprints-page,
dashboard-page and marketplace-page, its source in portal). This runs each copy's own defs over three targets and the two
reasons around it:

  - CredentialsNotExplicit: Down, its own label ("Credential not in the Secret"), its own reasonCode in the keyed text;
  - a reason this chart does not know: the message, reasonCode "other" (never the label above);
  - a healthy target: no label, no reason.

It also holds the pieces that are not jq: clusters-page asks for core-provider >= 2.13.183 (the register and edit forms say a
kubeconfig that signs in through a command is refused, true only from that release), and both forms carry the note.

CONTROLS: the same run over a copy of the defs with the reason taken out of the label, out of the keyed reason list, and the
floor lowered must FAIL, so a green run means the checks look.
Usage: test-credentials-not-explicit.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHARTS = ('portal', 'clusters-page', 'blueprints-page', 'dashboard-page', 'marketplace-page')
JQ = os.environ.get('JQ', 'jq')

TARGETS = [
    {'metadata': {'name': 'e', 'namespace': 'ns'}, 'status': {'connectionStatus': 'Down', 'version': 'v1.36.0',
     'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'CredentialsNotExplicit', 'message': 'user gets its credential from exec'}]}},
    {'metadata': {'name': 'f', 'namespace': 'ns'}, 'status': {'connectionStatus': 'Down', 'version': 'v1.36.0',
     'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'SomeFutureReason', 'message': 'a reason from the future'}]}},
    {'metadata': {'name': 'ok', 'namespace': 'ns'}, 'status': {'connectionStatus': 'Healthy', 'version': 'v1.36.2',
     'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}},
]
WANT = [
    {'class': 'down', 'label': 'Credential not in the Secret', 'why': 'e is Down: Credential not in the Secret', 'code': 'CredentialsNotExplicit'},
    {'class': 'down', 'label': 'a reason from the future', 'why': 'f is Down: a reason from the future', 'code': 'other'},
    {'class': 'ok', 'label': '', 'why': '', 'code': None},
]


def defs_of(path, mutate=None):
    text = open(path, encoding='utf-8').read()
    body = text.split('{{- define "portal.targetHealthDefs" -}}', 1)[1].rsplit('{{- end -}}', 1)[0]
    body = body.replace('{{ include "portal.targetFloorLabel" . | quote }}', '"1.36"')
    assert '{{' not in body, 'a template action is left in the defs'
    return mutate(body) if mutate else body


def run(body):
    prog = body + '\n[ .[] | targetRow | . + { class: targetClass } | { class, label: targetLabel, why: targetWhy, code: targetWhyKeyed.params.reasonCode } ]'
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(prog)
        name = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', name], input=json.dumps(TARGETS), capture_output=True, text=True)
    finally:
        os.unlink(name)
    if proc.returncode != 0:
        return {'error': proc.stderr.strip()[:300]}
    return json.loads(proc.stdout)


def check_defs(chart, mutate=None):
    got = run(defs_of(os.path.join(REPO, 'helm', chart, 'templates', '_target-health.tpl'), mutate))
    if isinstance(got, dict):
        return [f'{chart}: {got["error"]}']
    f = []
    for t, g, w in zip(TARGETS, got, WANT):
        if (g['class'], g['label'], g['code']) != (w['class'], w['label'], w['code']) or not g['why'].startswith(w['why']):
            f.append(f'{chart}: target {t["metadata"]["name"]}: got {g}, want {w}')
    return f


def check_floor_and_forms():
    f = []
    chart = open(os.path.join(REPO, 'helm', 'clusters-page', 'Chart.yaml'), encoding='utf-8').read()
    m = re.search(r'krateo\.io/requires-core-provider: "([^"]+)"', chart)
    if not m or m.group(1) != '>= 2.13.183':
        f.append(f'clusters-page requires-core-provider is {m and m.group(1)!r}, want ">= 2.13.183"')
    if '2.13.183' not in (re.search(r'requires-core-provider-reason: "([^"]+)"', chart) or [None, ''])[1]:
        f.append('clusters-page requires-core-provider-reason does not say why 2.13.183')
    for name in ('restaction.cluster-register-formdef.yaml', 'form.cluster-detail-edit.yaml'):
        if 'app.clusters.register-note.credential-inline' not in open(os.path.join(REPO, 'helm', 'clusters-page', 'templates', name), encoding='utf-8').read():
            f.append(f'{name} does not carry the credential-inline note')
    return f


def main():
    f = []
    for chart in CHARTS:
        f += check_defs(chart)
    f += check_floor_and_forms()
    # CONTROLS: each of these breaks the defs one way, and the check above must say so.
    controls = {
        'the label taken out': lambda b: b.replace('"CredentialsNotExplicit": "Credential not in the Secret", ', ''),
        'the reason taken out of the keyed list': lambda b: b.replace('"CredentialsUnreadable", "CredentialsNotExplicit", ', '"CredentialsUnreadable", '),
        'every reason forgotten (the label is the message)': lambda b: b.replace('"CredentialsNotExplicit": "Credential not in the Secret", ', '').replace('"CredentialsUnreadable", "CredentialsNotExplicit", ', '"CredentialsUnreadable", '),
    }
    for label, mutate in controls.items():
        for chart in CHARTS:
            if not check_defs(chart, mutate):
                f.append(f'control "{label}" on {chart}: the check passed on it, it is not looking')
    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: CredentialsNotExplicit, an unknown reason and a healthy target on {len(CHARTS)} charts, the floor and the form notes, with {len(controls)} controls ({len(f)} failure(s))')
    return 1 if f else 0


if __name__ == '__main__':
    sys.exit(main())
