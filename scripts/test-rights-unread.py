#!/usr/bin/env python3
"""A right or a gate that could not be read is never read as "no".

The rule of the portal: no answer leaves the control usable and only a clear "no" takes it away; a source whose gate (the read of its
destination page) failed, rather than being refused or not installed, is shown as not read and not left out as a page the caller may not
open. This runs the FINAL filters of the RESTActions that hold such a gate or probe over the three answers (yes, refusal, a failure)
and holds that the failure is not drawn as the refusal. Plain jq on the chart's own filters.
Usage: test-rights-unread.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=(), valued=())
import json
import os
import shutil
import subprocess
import tempfile

import _jqprog
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []
_cache = {}


def render(chart):
    if chart not in _cache:
        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, 'c')
            shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
            meta = os.path.join(dst, 'Chart.yaml')
            text = open(meta, encoding='utf-8').read()
            for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
                text = text.replace(ph, '0.0.0-test')
            open(meta, 'w', encoding='utf-8').write(text)
            out = subprocess.run(['helm', 'template', 't', dst], capture_output=True, text=True, check=True).stdout
        _cache[chart] = {d['metadata']['name']: d for d in yaml.safe_load_all(out) if isinstance(d, dict) and d.get('kind') == 'RESTAction'}
    return _cache[chart]


def final(chart, name, data):
    doc = render(chart)[name]
    p = subprocess.run(_jqprog.argv(JQ, doc['spec']['filter']), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode:
        failures.append(f'{name}: the final filter failed: {p.stderr.strip()[:200]}')
        return None
    return json.loads(p.stdout)


# GLOBAL SEARCH: a destination page's gate that FAILED (500, timeout) names its source in `unread`; a refusal or a 404 (the page is not
# this caller's / not installed) does not.
base = {'q': 'ab', 'compdefs': [], 'catalog': []}
for gate, err, want in (('gateBlueprintsError', {'code': 500, 'message': 'x'}, ['blueprint']), ('gateMarketplaceError', {'code': 504}, ['blueprint']),
                        ('gateCompositionsError', {'code': 500}, ['composition']), ('gateClustersError', {'message': 'context deadline exceeded'}, ['cluster']),
                        ('gateIncidentsError', {'code': 502}, ['incident']),
                        ('gateBlueprintsError', {'code': 403, 'message': 'forbidden'}, []), ('gateClustersError', {'code': 404}, []), ('gateIncidentsError', None, [])):
    data = dict(base)
    if err is not None:
        data[gate] = err
    out = final('search-page', 'global-search', data)
    if out is not None and sorted(u['type'] for u in out.get('unread', [])) != want:
        failures.append(f'global-search {gate} {err}: unread is {[u["type"] for u in out.get("unread", [])]}, wanted {want}')


# A SHORTCUT (the "Raise a request" button; the Marketplace link on a composition) stays when its gate or review could not be read and goes only on a clear
# no: the answer false, a refusal (403) or a 404 of the page, or nothing asked at all. The page the shortcut opens decides.
for chart, name, field in (('dashboard-page', 'dashboard-request-page', 'canRaiseRequest'), ('audit-page', 'audit-raise-page', 'canRaiseRequest')):
    for label, data, want in (('answered yes', {'raisePage': True}, True), ('answered no', {'raisePage': False}, False),
                              ('failed with a 500', {'raisePageError': [{'code': 500, 'message': 'x'}]}, True),
                              ('failed, no code (a timeout)', {'raisePageError': [{'message': 'context deadline exceeded'}]}, True),
                              ('refused (403)', {'raisePageError': [{'code': 403, 'message': 'forbidden'}]}, False),
                              ('not there (404)', {'raisePageError': [{'code': 404}]}, False), ('no gate at all', {}, False)):
        out = final(chart, name, data)
        if out is not None and out.get(field) != want:
            failures.append(f'{name} raise a request, {label}: {field} is {out.get(field)}, wanted {want}')

LBL = {'krateo.io/composition-definition-name': 'bp', 'krateo.io/composition-definition-namespace': 'krateo-system'}
COMP = {'name': 'c', 'namespace': 'ns', 'cds': [{'name': 'bp', 'ns': 'krateo-system', 'chart': 'bp', 'chartVersion': '1', 'chartUrl': ''}],
        'found': [{'apiVersion': 'composition.krateo.io/v1', 'kind': 'K', 'metadata': {'name': 'c', 'namespace': 'ns', 'labels': LBL}, 'status': {}}]}
for name in ('composition-detail', 'composition-detail-catalog'):
    for label, extra, want in (('answered yes', {'mayMarketplace': [{'allowed': True}]}, '/marketplace/bp'), ('answered no', {'mayMarketplace': [{'allowed': False}]}, ''),
                               ('failed with a 500', {'mayMarketplaceError': [{'code': 500}]}, '/marketplace/bp'),
                               ('refused (403)', {'mayMarketplaceError': [{'code': 403, 'message': 'forbidden'}]}, ''),
                               ('no review asked', {}, '')):
        out = final('compositions-page', name, dict(COMP, **extra))
        if out is not None and out['marketplace']['href'] != want:
            failures.append(f"{name} marketplace link, {label}: {out['marketplace']['href']!r}, wanted {want!r}")

# THE LINK TO A TRACE (an audit row's drawer and the records list): same rule as the shortcut above. Its gate (the read of the trace page) unread leaves the link; a clear
# no takes it away; and the record's own flags are a condition of their own: no trace recorded, or the id not usable, is no link whatever the gate says.
TID = '0123456789abcdef0123456789abcdef'
for label, gate, kept, tid, want in (('gate yes', {'tracePage': True}, '1', TID, True), ('gate no', {'tracePage': False}, '1', TID, False),
                                     ('gate failed (500)', {'tracePageError': [{'code': 500, 'message': 'x'}]}, '1', TID, True),
                                     ('gate failed, no code', {'tracePageError': [{'message': 'context deadline exceeded'}]}, '1', TID, True),
                                     ('gate refused (403)', {'tracePageError': [{'code': 403, 'message': 'forbidden'}]}, '1', TID, False),
                                     ('gate 404', {'tracePageError': [{'code': 404}]}, '1', TID, False), ('no gate at all', {}, '1', TID, False),
                                     ('gate yes, no trace recorded', {'tracePage': True}, '0', TID, False),
                                     ('gate failed, no trace recorded', {'tracePageError': [{'code': 500}]}, '0', TID, False),
                                     ('gate failed, flag unknown', {'tracePageError': [{'code': 500}]}, '', TID, False),
                                     ('gate failed, id unusable', {'tracePageError': [{'code': 500}]}, '1', 'nope', False)):
    out = final('audit-page', 'audit-record', dict(gate, recTraceKept=kept, recTraceId=tid))
    if out is not None and (out.get('trace') == 'open') != want:
        failures.append(f'audit-record trace link, {label}: trace is {out.get("trace")!r}, wanted open={want}')
    if kept == '1' and tid == TID:
        out = final('audit-page', 'audit-records', dict(gate))
        if out is not None and out.get('canOpenTraces') != want:
            failures.append(f'audit-records trace link, {label}: canOpenTraces is {out.get("canOpenTraces")}, wanted {want}')

for f in failures:
    print('FAIL', f)
print(f'{len(failures)} failed')
raise SystemExit(len(failures))
