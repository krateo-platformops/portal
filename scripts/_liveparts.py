"""Shared by the checks that model the catalog RESTActions: the live blueprints index a fixture names, as the EIGHT PARTS the registry fetcher keeps.

index merged inside every request. Many fixtures here still name `catalogLive` (the live Helm index as it is published) and `catalog` (the ConfigMap
snapshot): this turns them into the parts the fetcher would have written for them (the same merge, scripts/test-catalog-parts.py proves the
fetcher's own), so a check keeps saying what the live index adds, and 'ERROR' keeps meaning the parts could not be read."""
import json

LIVE_BASE = 'https://krateo-blueprints.github.io/charts/blueprints'


def as_read(data):
    """The input of a final filter, with the list the fetcher HAS read from the live index (status source live, one part present) unless the fixture
    says otherwise: without it the filter rightly says the list is not read (liveUnfetched). A fixture of an unread list sets catalogStatus itself."""
    if not isinstance(data, dict) or 'catalogStatus' in data:
        return data
    out = dict(data, catalogStatus={'result': 'OK', 'source': 'live'})
    if not any(k.startswith('catalogLive') for k in out):
        out['catalogLive0'] = {'apiVersion': 'v1', 'entries': {}}
    return out


def part_of(name, count=8):
    h = 7
    for c in name:
        h = (h * 31 + ord(c)) % 1000003
    return h % count


def _ver_key(v):
    v = str(v).lstrip('v').split('-')[0]
    return [int(x) if x.isdigit() else 0 for x in v.split('.')]


def live_as_parts(responses, raw=True):
    """raw: `responses` are raw step responses (a ConfigMap object for each part, the snapshot a ConfigMap); not raw: they are step OUTPUTS (what
    snowplow has put in the dict: each part and the snapshot the parsed index), for a check that runs a RESTAction's final filter directly."""
    # A fixture that names no status models a list the fetcher HAS read from the live index (status source live); a check of the unread list gives its own.
    status = {'result': 'OK', 'source': 'live'}
    status = {'data': {'status.json': json.dumps(status)}} if raw else status
    if 'catalogLive' not in responses:
        out = dict(responses)
        out.setdefault('catalogStatus', status)
        if not any(k.startswith('catalogLive') for k in out):
            empty = {'apiVersion': 'v1', 'entries': {}}
            out['catalogLive0'] = {'data': {'index.json': json.dumps(empty)}} if raw else empty
        return out
    out = {k: v for k, v in responses.items() if k != 'catalogLive'}
    live = responses['catalogLive']
    if not isinstance(live, str):
        out.setdefault('catalogStatus', status)
    if isinstance(live, str):                       # 'ERROR...': every part unread
        for i in range(8):
            out[f'catalogLive{i}'] = live if raw else None
            if not raw:
                out[f'catalogLive{i}Error'] = {'error': live}
        return out
    snap = responses.get('catalog')
    cur = {}
    if isinstance(snap, dict) and not raw:
        cur = snap.get('entries') or {}
    elif isinstance(snap, dict):
        try:
            cur = json.loads((snap.get('data') or {}).get('blueprints-index.json') or '{}').get('entries') or {}
        except ValueError:
            cur = {}

    def owned(v):
        if not isinstance(v, dict):
            return False
        if str((v.get('annotations') or {}).get('krateo.io/source-repo') or ''):
            return True
        return any(str(s).lower().startswith('https://github.com/krateo-blueprints/') for s in (v.get('sources') or []))
    parts = [{} for _ in range(8)]
    for name, vs in ((live or {}).get('entries') or {}).items():
        if not isinstance(vs, list) or not vs or not owned(vs[0]):
            continue
        lv = [dict(v, repoBase=LIVE_BASE) for v in vs if isinstance(v, dict)]
        have = {v.get('version') for v in lv}
        rest = [v for v in (cur.get(name) or []) if isinstance(v, dict) and v.get('version') not in have]
        parts[part_of(name)][name] = sorted(lv + rest, key=lambda v: _ver_key(v.get('version')), reverse=True)
    for i in range(8):
        out[f'catalogLive{i}'] = ({'data': {'index.json': json.dumps({'apiVersion': 'v1', 'entries': parts[i]})}} if raw else {'apiVersion': 'v1', 'entries': parts[i]})
    return out

