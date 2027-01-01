"""One press of a share action, as the frontend does it (hooks/readFirst.ts, 1.8.250): the reads in their order, then `mustHold`, then the reference a write carries.
Used by test-share-fresh-read.py ("Finish sharing", the Access page's form) and test-share-drawer.py (the window). `ev(program, input)` evaluates jq.

A Cluster answers a GET as the API server does: an object through a served version, a 404 that names a missing object, a 404 WITHOUT a name for a version that is not served, a 403."""
import json
from urllib.parse import parse_qs, urlsplit

GROUP = 'composition.krateo.io'
KINDS = {'orders': 'Orders', 'widgets': 'Widget'}


class Cluster:
    def __init__(self, served, objects, crds=True, defs=True, ending=(), denied=(), held=()):
        """held: the shares the person or group already has there, as an access.heldRead RESTAction answers them ({name, ns, composition, bound}); None = they could not be read (403)."""
        self.held = held
        """objects: {(ns, name): (uid, label)}; ending: versions waiting to be removed; denied: names the person may not read."""
        self.served, self.objects, self.crds, self.defs, self.ending, self.denied = list(served), dict(objects), crds, defs, list(ending), set(denied)

    def get(self, plural, version, ns, name):
        """(code, answer)"""
        details = {'name': name, 'group': GROUP, 'kind': plural}
        if name in self.denied:
            return 403, {'kind': 'Status', 'code': 403, 'reason': 'Forbidden', 'details': details, 'message': 'forbidden'}
        if version not in self.served:
            return 404, {'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'details': {}, 'message': 'the server could not find the requested resource'}
        if (ns, name) not in self.objects:
            return 404, {'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'details': details, 'message': 'not found'}
        uid, label = self.objects[(ns, name)]
        labels = {'krateo.io/composition-version': label} if label else {}
        return 200, {'apiVersion': f'{GROUP}/{version}', 'kind': KINDS[plural], 'metadata': {'name': name, 'namespace': ns, 'uid': uid, 'labels': labels}}


def strip(prog):
    p = prog.strip()
    return p[2:-1] if p.startswith('${') and p.endswith('}') else p


def fresh_answer(ev, restaction, picks, cluster):
    """What the RESTAction answers for these picks: its own iterators, filters and final filter over the cluster's answers."""
    stage = {s['name']: s for s in restaction['spec']['api']}
    out = {'picks': picks}

    def store(name, answers):
        good = [ev(strip(stage[name]['filter']), {name: body}) for code, body in answers if code == 200]
        bad = [body for code, body in answers if code != 200]
        if good:
            out[name] = good
        if bad:
            out[stage[name]['errorKey']] = bad

    crds = [i['plural'] for i in ev(strip(stage['crd']['dependsOn']['iterator']), out)]
    store('crd', [(200, {'spec': {'names': {'plural': p}, 'versions': [{'name': v, 'served': True} for v in cluster.served]}}) if cluster.crds else (403, {'kind': 'Status', 'code': 403}) for p in crds])
    if cluster.defs:
        out['defs'] = ev(strip(stage['defs']['filter']), {'defs': {'items': [{'status': {'resource': p, 'servedVersionsPendingPrune': [{'version': v} for v in cluster.ending]}} for p in crds]}})
    else:
        out['defsError'] = {'kind': 'Status', 'code': 403}
    for name in ('label', 'fresh'):
        store(name, [cluster.get(i['plural'], i['version'], i['ns'], i['name']) for i in ev(strip(stage[name]['dependsOn']['iterator']), out)])
    return {'status': ev(strip(restaction['spec']['filter']), out)}


def press(ev, restaction, read_first, submitted, at_fresh, at_live=None):
    """{'stopped': why, 'asked': the paths, 'read': the answers}; stopped is '' when the write may go. at_fresh: the cluster as the first
    read (the RESTAction) finds it; at_live: the cluster as the read of the composition itself finds it, when it changed between the two."""
    at_live = at_live or at_fresh
    read, asked = {}, []
    # the frontend looks at the setup before the first read; a field that is not drawn is not submitted: nothing to read
    if any(e.get('each') and not isinstance(submitted.get(e['each'], []), list) for e in read_first['reads']):
        return {'stopped': 'bad-setup', 'asked': asked, 'read': read}
    for entry in read_first['reads']:
        field = entry.get('each')
        answers = []
        for json_ in ([dict(submitted, **{field: x}) for x in submitted.get(field, [])] if field else [submitted]):
            path = ev(strip(entry['path']), {'json': json_, 'read': read})
            asked.append(path)
            q = {k: v[0] for k, v in parse_qs(urlsplit(path).query).items()}
            if q['resource'] == 'restactions' and q['name'].endswith('-held'):
                answers.append({'status': {'known': at_fresh.held is not None, 'denied': at_fresh.held is None, 'held': list(at_fresh.held or ()), 'taken': [], 'left': []}})
                continue
            if q['resource'] == 'restactions':
                answers.append(fresh_answer(ev, restaction, json.loads(q['extras'])['picks'], at_fresh))
                continue
            code, body = at_live.get(q['resource'], q['apiVersion'].split('/')[1], q['namespace'], q['name'])
            if code != 200:
                return {'stopped': f'read-failed {code}', 'asked': asked, 'read': read}
            answers.append(body)
        read[entry['name']] = answers if field else answers[0]
    for check in read_first['mustHold']:
        if ev(strip(check['that']), {'json': submitted, 'read': read}) is not True:
            return {'stopped': check['messageKey'].rsplit('.', 1)[1], 'asked': asked, 'read': read}
    return {'stopped': '', 'asked': asked, 'read': read}
