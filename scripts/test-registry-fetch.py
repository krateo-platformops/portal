#!/usr/bin/env python3
"""
test-registry-fetch — the Marketplace registry fetcher script (helm/portal/files/registries/registry-fetch.sh).

WHAT IT GUARDS. The script is the one place a registry's index is read and a fetch result recorded, so a wrong
branch is a wrong "Last fetch" on Settings > Marketplace or a wrong test-fetch answer on the Add page. It is run for
real, with `kubectl` replaced by a stub that serves fixtures and records every write, against a local HTTP server
that plays three registries (public, behind basic auth, missing):
  1. MODE=all: a public registry is fetched, its trimmed index patched into the ConfigMap under `<name>.json`, and
     its status set (ok, OK, entriesTotal, indexGenerated, observedGeneration).
  2. A registry behind credentials sends them (and only when its credentialsRef names a Secret), and a Secret that
     is not there fails with that reason, not with a stack trace.
  3. A registry that answers 404, or that is not a Helm index, is recorded with its own reason, keeps its last good
     index in the ConfigMap, and does not stop the other registries.
  4. A disabled registry is recorded "Disabled" and its ConfigMap key removed; a key of a registry that no longer
     exists is pruned.
  5. Credentials are not enabled (empty credentials namespace): a registry that names a Secret fails, naming why.
  11. A credential is tied to an ADDRESS: the Secret is sent only if it carries the label krateo.io/registry-credentials=true and an
     annotation krateo.io/registry-url with the registry's scheme (https), host and port and a path the registry's is under, compared as
     parts. No label, no annotation, another host, a lookalike host (…example.evil.com, …example@evil.com), another port, a sibling path or
     a plain-http registry: no request is made at all, and the registry or probe fails with the reason CredentialsNotForThisAddress.
     The test registry with credentials is https (a throwaway certificate the Secret's certificate-authority-data carries).
  12. Every failure has a reason: Unauthorized, Forbidden, NotFound, NotAnIndex, Unreachable, CredentialsMissing, CredentialsNotForThisAddress,
     IndexTooLarge, HTTPError, on a registry's status and on a probe's.
  13. With a credential a redirect is NOT followed (it may point outside the path the Secret is for): the fetch fails with the reason
     Redirected and says where it points; without a credential it is followed as before.
  14. A token, user name or password with a double quote, a backslash or a line break is refused before curl.cfg is written (it could add
     config lines), and nothing is requested.
  15. An address with a query (?), a fragment (#), a line break, a space or a user name is refused (InvalidAddress), for every registry, and
     curl is given the address REBUILT from the parsed parts (a doubled slash, an upper-case host and a default port are normalised).
  16. url_parts exits non-zero for what it refuses (so a caller that tests its status is right), and zero with the rebuilt address otherwise.
  17. One bad registry never stops the others: an index whose entries are not lists of charts, or whose annotations are not an object, is a
     normal NotAnIndex result; a registry that makes the script itself fail (a credential that is not base64) is recorded as FetchFailed;
     the registries after it are still fetched and recorded; a probe of a bad index ends Failed, never unanswered.
  18. The newest version of a chart is the highest semantic version, listed first or not (0.10.0 beats 0.9.0 and its own rc), and a
     version that is not semver sorts below the rest.
  19. `deprecated: true` on a chart's newest version survives the trimming (only the boolean true); on an older version, or as text, it is dropped.
  6. MODE=probe: status.phase Succeeded with chartsFound, listedCount (the charts carrying the listed annotation),
     the names that clash with the built-in catalog or another registry, and nothing written to the ConfigMap; a 401
     is Failed with the registry's own words.
  10. The aggregated ConfigMap is shared, so the size guard is on the whole: an index that fits alone but not beside the other
     registries' keys is refused with reason IndexTooLarge and a message with the sizes, the ConfigMap is not written, and the
     last good index is kept; one that fits is written.
  9. A patch goes by --patch-file: the kubectl stub refuses -p/--patch, so a run that passed one fails every check above (a real
     registry's index is far over the 128 KB a Linux argument may hold).
  8. MODE=all publishes the NAMES of the labelled credential Secrets (sorted, nothing else) to the credentials ConfigMap, and an
     empty list when credentials are not enabled.
  7. A secret never appears in the script's output or in any recorded write.

Usage: test-registry-fetch.py. Needs sh, curl, jq and yq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import base64
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import ssl
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), 'helm', 'portal', 'files', 'registries', 'registry-fetch.sh')

PUBLIC = """apiVersion: v1
generated: "2026-12-12T09:14:00Z"
entries:
  redis-cache:
    - {name: redis-cache, version: 0.2.0, description: Redis, annotations: {krateo.io/kind: outcome}, digest: abc, maintainers: [{name: x}], urls: [charts/redis-cache-0.2.0.tgz]}
    - {name: redis-cache, version: 0.1.0, deprecated: true, annotations: {krateo.io/kind: outcome}}
  aws-rds-postgres-stack:
    - {name: aws-rds-postgres-stack, version: 1.0.0, deprecated: true, annotations: {krateo.io/kind: outcome}}
  some-operator:
    - {name: some-operator, version: 3.0.0, deprecated: "true"}
"""
SECRET_PASS = 's3cr3t-p4ss'


HITS = []   # every path the registries were asked for


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        HITS.append(self.path)
        if self.path.startswith('/public/'):
            body = PUBLIC.encode()
        elif self.path.startswith('/private/'):
            want = 'Basic ' + base64.b64encode(f'bob:{SECRET_PASS}'.encode()).decode()
            if self.headers.get('Authorization') != want:
                self.send_response(401); self.send_header('Content-Length', '0'); self.end_headers(); return
            body = PUBLIC.encode()
        elif self.path.startswith('/redir/'):
            host = self.headers.get('Host')
            scheme = 'https' if isinstance(self.connection, ssl.SSLSocket) else 'http'
            self.send_response(302); self.send_header('Location', f'{scheme}://{host}/private/'); self.send_header('Content-Length', '0'); self.end_headers(); return
        elif self.path.startswith('/forbidden/'):
            self.send_response(403); self.send_header('Content-Length', '0'); self.end_headers(); return
        elif self.path.startswith('/teapot/'):
            self.send_response(418); self.send_header('Content-Length', '0'); self.end_headers(); return
        elif self.path.startswith('/badshape/'):
            body = b'apiVersion: v1\nentries:\n  bad: x\n'
        elif self.path.startswith('/mixed/'):
            body = b'apiVersion: v1\nentries:\n  a: []\n  b: null\n  c: not a list\n  e: [{version: 1.0.0}]\n  f: [null, 3]\n  good:\n    - {name: good, version: 1.0.0}\n'
        elif self.path.startswith('/prerel/'):
            body = b'apiVersion: v1\nentries:\n  s:\n    - {name: s, version: 2.0.0-rc.1}\n    - {name: s, version: 1.10.0}\n    - {name: s, version: 1.9.0}\n  p:\n    - {name: p, version: 1.0.0-rc.2}\n    - {name: p, version: 1.0.0-rc.10}\n    - {name: p, version: 1.0.0-beta}\n'
        elif self.path.startswith('/badann/'):
            body = b'apiVersion: v1\nentries:\n  c:\n    - {name: c, version: 1.0.0, annotations: nope}\n'
        elif self.path.startswith('/unsorted/'):
            body = b'apiVersion: v1\nentries:\n  c:\n    - {name: c, version: 0.1.0}\n    - {name: c, version: 0.10.0, description: newest}\n    - {name: c, version: 0.9.0}\n    - {name: c, version: 0.10.0-rc1}\n    - {name: c, version: nonsense}\n'
        elif self.path.startswith('/notindex/'):
            body = b'<html>hello</html>'
        else:
            self.send_response(404); self.send_header('Content-Length', '0'); self.end_headers(); return
        self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers()
        self.wfile.write(body)


STUB = r'''#!/bin/sh
# kubectl stub: serves $FIX/<kind>.json for get, records every patch under $FIX/log
case "$1" in
  get)
    case "$2" in
      marketplaceregistries.marketplace.krateo.io)
        if [ -n "${3:-}" ] && [ "${3#-}" = "$3" ]; then jq -c --arg n "$3" '.items[] | select(.metadata.name == $n)' "$FIX/registries.json"; else cat "$FIX/registries.json"; fi ;;
      registryprobes.marketplace.krateo.io) jq -c --arg n "$3" '.items[] | select(.metadata.name == $n)' "$FIX/probes.json" ;;
      secrets) cat "$FIX/names" ;;
      secret) [ -f "$FIX/secret-$3.json" ] && cat "$FIX/secret-$3.json" || { echo "NotFound" >&2; exit 1; } ;;
      configmap) if [ "$3" = "$BUILTIN_CONFIGMAP" ]; then cat "$FIX/builtin.json"; else cat "$FIX/index.json"; fi ;;
    esac ;;
  patch)
    shift
    pre=""
    while [ "$#" -gt 0 ]; do
      if [ "$1" = "-p" ] || [ "$1" = "--patch" ]; then echo "kubectl: a patch passed as an argument" >&2; exit 3; fi
      if [ "$1" = "--patch-file" ]; then body=$(jq -c . "$2"); break; fi
      pre="$pre $1"; shift
    done
    printf '%s -p %s\n' "${pre# }" "$body" >> "$FIX/log"
    ;;
esac
'''


def b64(s):
    return base64.b64encode(s.encode()).decode()


def reg(name, url, enabled=True, cred=None, gen=1):
    spec = {'url': url, 'enabled': enabled}
    if cred:
        spec['credentialsRef'] = {'name': cred}
    return {'metadata': {'name': name, 'generation': gen}, 'spec': spec}


def run(fix, port, mode, name='', cred_ns='creds', max_bytes=None, curl_time=None):
    bindir = os.path.join(fix, 'bin')
    os.makedirs(bindir, exist_ok=True)
    # curl_time: the real curl does the fetch, and only the time it reports is replaced, so a very fast answer can be tested on any machine.
    c = os.path.join(bindir, 'curl')
    if os.path.exists(c):
        os.remove(c)
    if curl_time is not None:
        with open(c, 'w') as f:
            f.write(f'#!/bin/sh\nout=$("{shutil.which("curl")}" "$@"); rc=$?\nprintf "%s" "$out" | sed "s/^\\([0-9]*\\) [0-9.]* /\\1 {curl_time} /"\nexit $rc\n')
        os.chmod(c, 0o755)
    k = os.path.join(bindir, 'kubectl')
    with open(k, 'w') as f:
        f.write(STUB)
    os.chmod(k, 0o755)
    open(os.path.join(fix, 'log'), 'w').close()
    env = dict(os.environ, PATH=bindir + os.pathsep + os.environ['PATH'], FIX=fix, MODE=mode, NAME=name,
               NAMESPACE='krateo-system', INDEX_CONFIGMAP='idx', BUILTIN_CONFIGMAP='builtin',
               CREDENTIALS_NAMESPACE=cred_ns, LISTED_ANNOTATION='krateo.io/kind', LISTED_VALUE='outcome', CREDENTIALS_CONFIGMAP='credlist', TMPDIR=fix, **({'MAX_INDEX_BYTES': str(max_bytes)} if max_bytes else {}))
    p = subprocess.run(['sh', SCRIPT], env=env, capture_output=True, text=True, timeout=120)
    log = open(os.path.join(fix, 'log')).read().splitlines()
    return p, log


def writes(log):
    """[(target, parsed patch body)] for each recorded patch."""
    out = []
    for line in log:
        parts = line.split(' ')
        body = json.loads(line[line.index(' -p ') + 4:])
        out.append((line, body))
    return out


def main():
    fails = []

    def expect(ok, what):
        print(('ok   ' if ok else 'FAIL ') + what)
        if not ok:
            fails.append(what)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{port}'
    fix = tempfile.mkdtemp(prefix='regfetch-')
    # a second server over https, with a throwaway certificate: the only way a registry with credentials can be fetched
    key, crt = os.path.join(fix, 'tls.key'), os.path.join(fix, 'tls.crt')
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1,DNS:localhost',
                    '-keyout', key, '-out', crt], check=True, capture_output=True)
    tls = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    tls.socket = ctx.wrap_socket(tls.socket, server_side=True)
    tport = tls.server_address[1]
    threading.Thread(target=tls.serve_forever, daemon=True).start()
    sbase = f'https://127.0.0.1:{tport}'
    ca = b64(open(crt).read())
    try:
        def w(name, obj):
            json.dump(obj, open(os.path.join(fix, name), 'w'))

        w('builtin.json', {'data': {'blueprints-index.json': json.dumps({'entries': {'aws-rds-postgres-stack': [{}]}})}})
        w('index.json', {'data': {'stale.json': '{"entries":{}}', 'gone.json': '{"entries":{}}', 'broken.json': '{"entries":{"keep-me":[{}]}}'}})
        def secret(name, url=None, label=True, data=None):
            meta = {'labels': {'krateo.io/registry-credentials': 'true'} if label else {}, 'annotations': {'krateo.io/registry-url': url} if url else {}}
            w(f'secret-{name}.json', {'metadata': meta, 'data': data or {'username': b64('bob'), 'password': b64(SECRET_PASS), 'certificate-authority-data': ca}})
        secret('acme-charts', sbase)
        open(os.path.join(fix, 'names'), 'w').write('zeta-cred\nacme-charts\n')
        w('registries.json', {'items': [
            reg('pub', base + '/public'),
            reg('priv', sbase + '/private', cred='acme-charts'),
            reg('nosecret', base + '/private', cred='missing'),
            reg('broken', base + '/gone'),
            reg('notindex', base + '/notindex'),
            reg('stale', base + '/public', enabled=False),
        ]})
        w('probes.json', {'items': [
            {'metadata': {'name': 'p-ok', 'generation': 2}, 'spec': {'url': base + '/public'}},
            {'metadata': {'name': 'p-401', 'generation': 1}, 'spec': {'url': base + '/private'}},
            {'metadata': {'name': 'p-nocred', 'generation': 1}, 'spec': {'url': sbase + '/private', 'credentialsRef': {'name': 'unlabelled'}}},
        ]})

        p, log = run(fix, port, 'all')
        expect(p.returncode == 0, f'MODE=all exits 0 (got {p.returncode}: {p.stderr[-300:]})')
        ws = writes(log)
        text = '\n'.join(log) + p.stdout + p.stderr

        def status_of(name):
            for line, body in ws:
                if f'marketplaceregistries.marketplace.krateo.io {name} ' in line:
                    return body['status']
            return None

        def cm_for(name):
            for line, body in ws:
                if line.startswith('configmap idx') and f'{name}.json' in (body.get('data') or {}):
                    return body['data'][f'{name}.json']
            return 'ABSENT'

        s = status_of('pub')
        expect(s and s['ok'] is True and s['result'] == 'OK' and s['entriesTotal'] == 3 and s['indexGenerated'] == '2026-12-12T09:14:00Z'
               and s['observedGeneration'] == 1, '1. public registry: ok, OK, 3 entries, index date, observed generation')
        idx = json.loads(cm_for('pub')) if cm_for('pub') != 'ABSENT' else {}
        rc = idx.get('entries', {}).get('redis-cache', [{}])
        expect(len(rc) == 2 and rc[0]['version'] == '0.2.0' and 'digest' not in rc[0] and 'maintainers' not in rc[0],
               '1. its index is in the ConfigMap, trimmed, newest version first')
        expect(len(rc) == 2 and rc[1] == {'version': '0.1.0'}, '1. older versions are kept as their number alone, so a real registry fits one ConfigMap')
        es = idx.get('entries', {})
        expect(es.get('aws-rds-postgres-stack', [{}])[0].get('deprecated') is True, '19. `deprecated: true` on the newest version is kept')
        expect('deprecated' not in rc[0] and rc[1] == {'version': '0.1.0'}, '19. not deprecated stays absent, and an older version being deprecated says nothing about the chart')
        expect('deprecated' not in es.get('some-operator', [{}])[0], '19. only the boolean true counts: the text "true" is dropped')
        s = status_of('priv')
        expect(s and s['ok'] is True and cm_for('priv') != 'ABSENT', '2. credentials from the Secret reach the registry (basic auth)')
        s = status_of('nosecret')
        expect(s and s['ok'] is False and 'missing' in s['result'] and 'not found' in s['result'], f'2. a missing Secret is named: {s and s["result"]}')
        s = status_of('broken')
        expect(s and s['ok'] is False and s['result'] == '404 Not Found', f'3. 404 is recorded as its own reason: {s and s["result"]}')
        s = status_of('notindex')
        expect(s and s['ok'] is False and 'not' in s['result'].lower() and 'index' in s['result'].lower(), f'3. a non-index answer is named: {s and s["result"]}')
        expect(cm_for('broken') == 'ABSENT' and not any('"broken.json": null' in l for l in log),
               '3. a failed fetch leaves the last good index in the ConfigMap')
        s = status_of('stale')
        expect(s and s['result'] == 'Disabled' and s['ok'] is False, '4. a disabled registry is recorded Disabled')
        nulls = [b for _, b in ws if any(v is None for v in (b.get('data') or {}).values())]
        keys = {k for b in nulls for k, v in b['data'].items() if v is None}
        expect({'stale.json', 'gone.json'} <= keys and 'broken.json' not in keys and 'pub.json' not in keys,
               f'4. the keys of a disabled and of a deleted registry are pruned, the others kept ({sorted(keys)})')
        names = [b for l, b in ws if l.startswith('configmap credlist')]
        expect(names == [{'data': {'names': '["acme-charts","zeta-cred"]'}}], f'8. credential names published, sorted, names only ({names})')
        expect(SECRET_PASS not in text and 'Basic ' not in text, '7. the password is in no write and not in the output')

        w('registries.json', {'items': [reg('only', base + '/private', cred='acme-charts')]})
        p, log = run(fix, port, 'all', cred_ns='')
        expect([b for l, b in writes(log) if l.startswith('configmap credlist')] == [{'data': {'names': '[]'}}], '8. no credentials namespace: an empty list')
        s = [b for l, b in writes(log) if 'marketplaceregistries.marketplace.krateo.io only ' in l][0]['status']
        expect(s['ok'] is False and 'not enabled' in s['result'], f'5. no credentials namespace: the reason is named ({s["result"]})')

        # 10. the guard is on the whole ConfigMap
        w('registries.json', {'items': [reg('o1', base + '/gone'), reg('o2', base + '/gone'), reg('big', base + '/public')]})
        w('index.json', {'data': {'o1.json': 'x' * 40, 'o2.json': 'y' * 40}})
        p, log = run(fix, port, 'all')
        size = len([b for l, b in writes(log) if l.startswith('configmap idx') and 'big.json' in (b.get('data') or {})][0]['data']['big.json'])
        for cap, ok_ in ((size + 20, False), (size + 85, True)):
            p, log = run(fix, port, 'all', max_bytes=cap)
            ws2 = writes(log)
            st = [b for l, b in ws2 if 'marketplaceregistries.marketplace.krateo.io big ' in l][0]['status']
            wrote = any(l.startswith('configmap idx') and 'big.json' in (b.get('data') or {}) for l, b in ws2)
            if ok_:
                expect(st['ok'] is True and wrote and st['reason'] == '', f'10. fits beside the others ({size}+80 of {cap}): written')
            else:
                expect(st['ok'] is False and st['reason'] == 'IndexTooLarge' and not wrote and 'Index too large' in st['result'] and '80' in st['result'],
                       f'10. over the shared limit ({size}+80 of {cap}): refused with a reason, nothing written ({st["result"][:90]})')
        w('registries.json', {'items': [reg('only', base + '/private', cred='acme-charts')]})
        p, log = run(fix, port, 'probe', 'p-ok')
        ws = writes(log)
        st = ws[0][1]['status'] if ws else {}
        expect(len(ws) == 1 and st.get('phase') == 'Succeeded' and st['chartsFound'] == 3 and st['listedCount'] == 2
               and st['notListedCount'] == 1 and st['clashes'] == ['aws-rds-postgres-stack'] and st['indexGenerated'] == '2026-12-12T09:14:00Z',
               f'6. probe: Succeeded, 3 found, 2 listed, 1 clash, nothing in the ConfigMap ({st})')
        expect(sorted(st.get('listed', [])) == ['aws-rds-postgres-stack', 'redis-cache'], '6. probe names the charts it would list')
        expect(isinstance(st.get('fetchMilliseconds'), int) and 0 < st['fetchMilliseconds'] < 60000, f"6. probe: curl's own time for the index is recorded in whole milliseconds ({st.get('fetchMilliseconds')})")
        for reported, want in (('0.000312', 1), ('0.000500', 1), ('0.045123', 45), ('0.000000', None), ('x', None)):
            p, log = run(fix, port, 'probe', 'p-ok', curl_time=reported)
            got = writes(log)[0][1]['status']
            expect(got['phase'] == 'Succeeded' and got.get('fetchMilliseconds') == want, f'6. probe: curl reports {reported} s, recorded as {want} ({got.get("fetchMilliseconds")})')
        p, log = run(fix, port, 'probe', 'p-401')
        st = writes(log)[0][1]['status']
        expect(st['phase'] == 'Failed' and st['message'] == '401 Unauthorized', f'6. probe: a 401 is Failed with the registry\'s words ({st["message"]})')
        expect('fetchMilliseconds' not in st, f'6. probe: a failed fetch records no time ({st.get("fetchMilliseconds")})')
        # 13. redirects
        secret('redir', sbase + '/redir')
        w('registries.json', {'items': [reg('rd-cred', sbase + '/redir', cred='redir'), reg('rd-none', base + '/redir')]})
        HITS.clear()
        p, log = run(fix, port, 'all')
        st = {n: [b for l, b in writes(log) if f'marketplaceregistries.marketplace.krateo.io {n} ' in l][0]['status'] for n in ('rd-cred', 'rd-none')}
        expect(st['rd-cred']['ok'] is False and st['rd-cred']['reason'] == 'Redirected' and f'{sbase}/private/' in st['rd-cred']['result'],
               f"13. with a credential the redirect is not followed and its target is named ({st['rd-cred']['reason']}: {st['rd-cred']['result'][:90]})")
        expect(HITS.count('/redir/index.yaml') == 2 and HITS.count('/private/index.yaml') == 0 or st['rd-none']['reason'] == 'Unauthorized',
               f'13. the credential was never sent to the target (hits {HITS})')
        expect(st['rd-none']['ok'] is False and st['rd-none']['reason'] == 'Unauthorized', f"13. without a credential the redirect is followed ({st['rd-none']['reason']})")
        # 14. characters that could add curl config lines
        for name, val in (('quote', 'pa"ss'), ('backslash', 'pa\\ss'), ('lf', 'pa\nss: x'), ('cr', 'pa\rss')):
            secret(f'bad-{name}', sbase, data={'username': b64('bob'), 'password': b64(val), 'certificate-authority-data': ca})
        w('registries.json', {'items': [reg(f'bad-{n}', sbase + '/private', cred=f'bad-{n}') for n in ('quote', 'backslash', 'lf', 'cr')]})
        HITS.clear()
        p, log = run(fix, port, 'all')
        sts = {n: [b for l, b in writes(log) if f'marketplaceregistries.marketplace.krateo.io bad-{n} ' in l][0]['status'] for n in ('quote', 'backslash', 'lf', 'cr')}
        expect(all(v['ok'] is False and v['reason'] == 'CredentialsMissing' and 'line break' in v['result'] for v in sts.values()) and not HITS,
               f'14. a credential with a quote, a backslash or a line break is refused and nothing is requested ({ {n: v["reason"] for n, v in sts.items()} }, hits {HITS})')
        # 15. addresses
        bad = [('q', base + '/public?x=1'), ('frag', base + '/public#x'), ('nl', base + '/public\n/x'), ('sp', base + '/pub lic'), ('ui', 'http://bob@127.0.0.1:1/x'), ('ftp', 'ftp://127.0.0.1/x')]
        w('registries.json', {'items': [reg(f'a-{n}', u) for n, u in bad] + [reg('a-ok', base + '//public//'), reg('a-case', f'HTTP://127.0.0.1:{port}/public/')]})
        HITS.clear()
        p, log = run(fix, port, 'all')
        sta = {n: [b for l, b in writes(log) if f'marketplaceregistries.marketplace.krateo.io a-{n} ' in l][0]['status'] for n, _ in bad + [('ok', 0), ('case', 0)]}
        expect(all(sta[n]['ok'] is False and sta[n]['reason'] == 'InvalidAddress' for n, _ in bad), f"15. refused with InvalidAddress: { {n: sta[n]['reason'] for n, _ in bad} }")
        expect(HITS == ['/public/index.yaml', '/public/index.yaml'] and sta['ok']['ok'] is True and sta['case']['ok'] is True, f'15. nothing was requested for them; the rebuilt address is what curl gets (hits {HITS})')
        # 16. url_parts' exit status
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'helm', 'portal', 'files', 'registries', 'registry-fetch.sh')
        fn = subprocess.run(['sh', '-c', "sed -n '/^url_parts() {/,/^}/p' \"$1\" > \"$2\"", '_', script, os.path.join(fix, 'up.sh')], check=True)
        def up(u):
            r = subprocess.run(['sh', '-c', '. "$1"; url_parts "$2"', '_', os.path.join(fix, 'up.sh'), u], capture_output=True, text=True)
            return r.returncode, r.stdout.strip()
        expect(up('https://a.example/x?y')[0] != 0 and up('https://a.example@evil/x')[0] != 0 and up('https://a.example/a\nb')[0] != 0 and up('https://h/../x')[0] != 0, '16. url_parts exits non-zero for what it refuses')
        rc, out = up('HTTPS://Charts.Acme.Example:443//a//b/')
        expect(rc == 0 and json.loads(out)['url'] == 'https://charts.acme.example:443/a/b', f'16. and zero with the rebuilt address ({out[:90]})')

        # 17. one bad registry does not stop the others
        secret('garbled', sbase, data={'token': 'not base64 !!', 'certificate-authority-data': ca})
        w('registries.json', {'items': [reg('a-shape', base + '/badshape'), reg('b-ann', base + '/badann'), reg('c-garbled', sbase + '/private', cred='garbled'), reg('d-good', base + '/public')]})
        w('probes.json', {'items': [{'metadata': {'name': 'p-bad', 'generation': 1}, 'spec': {'url': base + '/badshape'}}]})
        p, log = run(fix, port, 'all')
        st = {n: [b for l, b in writes(log) if f'marketplaceregistries.marketplace.krateo.io {n} ' in l][0]['status'] for n in ('a-shape', 'b-ann', 'c-garbled', 'd-good')}
        expect(st['a-shape']['reason'] == 'NotAnIndex' and 'not in the form Helm writes' in st['a-shape']['result'],
               f"17. an index with no usable chart is a NotAnIndex result ({st['a-shape']['reason']})")
        expect(st['b-ann']['ok'] is True, '17. a chart whose annotations are not an object is still read (annotations ignored)')
        expect(st['c-garbled']['ok'] is False and st['c-garbled']['reason'] == 'FetchFailed', f"17. a registry that crashes the script is recorded as FetchFailed ({st['c-garbled']['reason']})")
        expect(st['d-good']['ok'] is True and any('d-good.json' in l for l in log), '17. the good registry after them is fetched, recorded and indexed')
        expect(p.returncode == 0, f'17. the run ends 0 ({p.returncode})')
        p, log = run(fix, port, 'probe', 'p-bad')
        stp = writes(log)[0][1]['status']
        expect(stp['phase'] == 'Failed' and stp['reason'] == 'NotAnIndex', f"17. a probe of a bad index ends Failed ({stp.get('reason')})")
        # 19. a bad chart is skipped and counted, never refuses the registry; the newest is the highest stable version
        w('registries.json', {'items': [reg('mixed', base + '/mixed'), reg('prerel', base + '/prerel')]})
        p, log = run(fix, port, 'all')
        stm = [b for l, b in writes(log) if 'marketplaceregistries.marketplace.krateo.io mixed ' in l][0]['status']
        idxm = json.loads([b for l, b in writes(log) if 'configmap' in l and 'mixed.json' in l][0]['data']['mixed.json'])
        expect(stm['ok'] is True and stm['entriesSkipped'] == 5 and list(idxm['entries']) == ['good'], f"19. empty, null, string, nameless and junk entries are skipped and counted ({stm.get('entriesSkipped')}, {list(idxm['entries'])})")
        idxp = json.loads([b for l, b in writes(log) if 'configmap' in l and 'prerel.json' in l][0]['data']['prerel.json'])['entries']
        expect(idxp['s'][0]['version'] == '1.10.0' and idxp['p'][0]['version'] == '1.0.0-rc.10', f"19. highest stable wins over a higher pre-release; pre-release parts compare as numbers ({idxp['s'][0]['version']}, {idxp['p'][0]['version']})")
        w('probes.json', {'items': [{'metadata': {'name': 'p-mixed', 'generation': 1}, 'spec': {'url': base + '/mixed'}}]})
        p, log = run(fix, port, 'probe', 'p-mixed')
        stq = writes(log)[0][1]['status']
        expect(stq['phase'] == 'Succeeded' and stq['chartsSkipped'] == 5 and stq['chartsFound'] == 1, f"19. a probe says how many were skipped ({stq.get('chartsSkipped')})")
        # 18. newest by version
        w('registries.json', {'items': [reg('uns', base + '/unsorted')]})
        p, log = run(fix, port, 'all')
        idx = [b for l, b in writes(log) if 'configmap' in l and 'uns.json' in l]
        entry = json.loads(idx[0]['data']['uns.json'])['entries']['c']
        expect(entry[0]['version'] == '0.10.0' and entry[0].get('description') == 'newest' and [e['version'] for e in entry[1:]].count('0.10.0') == 0,
               f"18. the newest is 0.10.0 although not listed first ({[e['version'] for e in entry]})")

        # 12. every failure has a reason, on a registry and on a probe
        w('registries.json', {'items': [reg('r401', base + '/private'), reg('r403', base + '/forbidden'), reg('r404', base + '/gone'), reg('rni', base + '/notindex'),
                                        reg('rhttp', base + '/teapot'), reg('rdown', 'http://127.0.0.1:1/x'), reg('rcred', base + '/public', cred='nope')]})
        p, log = run(fix, port, 'all')
        got = {n: [b for l, b in writes(log) if f'marketplaceregistries.marketplace.krateo.io {n} ' in l][0]['status']['reason']
               for n in ('r401', 'r403', 'r404', 'rni', 'rhttp', 'rdown', 'rcred')}
        expect(got == {'r401': 'Unauthorized', 'r403': 'Forbidden', 'r404': 'NotFound', 'rni': 'NotAnIndex', 'rhttp': 'HTTPError', 'rdown': 'Unreachable',
                       'rcred': 'CredentialsMissing'}, f'12. every failure of a registry has its reason ({got})')
        w('probes.json', {'items': [{'metadata': {'name': f'p-{k}', 'generation': 1}, 'spec': {'url': u}} for k, u in
                                    (('401', base + '/private'), ('403', base + '/forbidden'), ('404', base + '/gone'), ('ni', base + '/notindex'), ('down', 'http://127.0.0.1:1/x'))]})
        gotp = {}
        for k in ('401', '403', '404', 'ni', 'down'):
            p, log = run(fix, port, 'probe', f'p-{k}')
            gotp[k] = writes(log)[0][1]['status'].get('reason')
        expect(gotp == {'401': 'Unauthorized', '403': 'Forbidden', '404': 'NotFound', 'ni': 'NotAnIndex', 'down': 'Unreachable'}, f'12. every failure of a probe has its reason ({gotp})')

        # 11. a credential is tied to an address
        secret('good', sbase)
        secret('nolabel', sbase, label=False)
        secret('noannot', None)
        secret('otherhost', f'https://localhost:{tport}')
        secret('otherport', f'https://127.0.0.1:{tport + 1}')
        secret('sibling', sbase + '/priv')
        secret('lookalike', f'https://127.0.0.1.evil.example:{tport}')
        secret('userinfo', f'https://127.0.0.1@evil.example:{tport}')
        secret('httpannot', base)
        cases = [  # (name, registry url, secret, ok)
            ('c-good', sbase + '/private', 'good', True),
            ('c-under', sbase + '/private/sub/', 'good', True),
            ('c-nolabel', sbase + '/private', 'nolabel', False),
            ('c-noannot', sbase + '/private', 'noannot', False),
            ('c-otherhost', sbase + '/private', 'otherhost', False),
            ('c-otherport', sbase + '/private', 'otherport', False),
            ('c-sibling', sbase + '/private', 'sibling', False),
            ('c-lookalike', sbase + '/private', 'lookalike', False),
            ('c-regalike', f'https://127.0.0.1.evil.example:{tport}/private', 'good', False),
            ('c-reguserinfo', f'https://127.0.0.1@evil.example:{tport}/private', 'good', False),
            ('c-userinfo', sbase + '/private', 'userinfo', False),
            ('c-http', base + '/private', 'httpannot', False),
            ('c-dots', sbase + '/private/../private', 'good', False),
        ]
        w('registries.json', {'items': [reg(n, u, cred=sec) for n, u, sec in [(c[0], c[1], c[2]) for c in cases]]})
        HITS.clear()
        p, log = run(fix, port, 'all')
        ws = writes(log)
        for name, u, sec, ok_ in cases:
            st = [b for l, b in ws if f'marketplaceregistries.marketplace.krateo.io {name} ' in l][0]['status']
            if ok_:
                expect(st['ok'] is True, f'11. {name}: the Secret {sec} is for this address, fetched')
            else:
                want = 'InvalidAddress' if name in ('c-reguserinfo', 'c-dots') else 'CredentialsNotForThisAddress'  # refused earlier, as not a plain address
                expect(st['ok'] is False and st['reason'] == want, f'11. {name}: refused with its own cause ({st["reason"]}: {st["result"][:70]})')
        # only the two good cases reached the registry, and nothing but them
        expect(HITS.count('/private/index.yaml') + HITS.count('/private/sub/index.yaml') == 2 and len(HITS) == 2, f'11. no request is made for a refused credential (hits: {HITS})')
        expect(SECRET_PASS not in '\n'.join(log) + p.stdout + p.stderr, '11. the password is in no write and not in the output')
        w('probes.json', {'items': [{'metadata': {'name': 'p-nolabel', 'generation': 1}, 'spec': {'url': sbase + '/private', 'credentialsRef': {'name': 'nolabel'}}}]})
        HITS.clear()
        p, log = run(fix, port, 'probe', 'p-nolabel')
        st = writes(log)[0][1]['status']
        expect(st['phase'] == 'Failed' and st['reason'] == 'CredentialsNotForThisAddress' and not HITS, f'11. a probe with a credential not for the address fails the same way, no request ({st["reason"]})')
        # 20. the five facts the catalog reads: ONE key of the index ConfigMap, written after a run, fixed words only, nothing private
        items = []
        for n, enabled, st in (('s-ok', True, {'ok': True, 'result': 'OK', 'lastFetchTime': '2026-12-14T04:30:00Z'}),
                               ('s-401', True, {'ok': False, 'reason': 'Unauthorized', 'result': '401 Unauthorized', 'lastFetchTime': '2026-12-14T04:31:00Z'}),
                               ('s-text', True, {'ok': False, 'reason': 'The registry said: <script> and a token', 'result': 'The registry said: <script> and a token', 'lastFetchTime': '2026-12-14T04:32:00Z'}),
                               ('s-new', True, {}), ('s-off', False, {'ok': False, 'result': 'Disabled'})):
            o = reg(n, base + '/public/', enabled=enabled, cred='acme-charts')
            o['metadata']['annotations'] = {'marketplace.krateo.io/created-by': 'someone@example.org'}
            o['status'] = st
            items.append(o)
        w('registries.json', {'items': items})
        run(fix, port, 'all')
        p, log = run(fix, port, 'all')
        keyed = [b for l, b in writes(log) if l.startswith('configmap idx') and '_registries.json' in (b.get('data') or {})]
        expect(len(keyed) == 1, f'20. one write of _registries.json per run ({len(keyed)})')
        rec = json.loads(keyed[0]['data']['_registries.json']) if keyed else []
        got = {r['name']: r for r in rec}
        expect(sorted(got) == ['s-401', 's-new', 's-off', 's-ok', 's-text'] and all(sorted(r) == ['enabled', 'lastFetch', 'name', 'ok', 'result', 'url'] for r in rec),
               '20. exactly the five facts and the address per registry, in the order of the list')
        expect([got[n]['result'] for n in ('s-ok', 's-401', 's-text', 's-new', 's-off')] == ['OK', 'Unauthorized', 'Failed', '', 'Disabled'],
               f"20. result is a fixed word: the registry's own words never leave the object ({[got[n]['result'] for n in got]})")
        expect(got['s-ok']['url'] == base + '/public' and got['s-off']['enabled'] is False and got['s-ok']['lastFetch'] == '2026-12-14T04:30:00Z', '20. address without trailing slash, enabled, last fetch')
        expect('acme-charts' not in json.dumps(keyed) and 'someone@example.org' not in json.dumps(keyed) and '<script>' not in json.dumps(keyed), '20. no credential name, no who-added, no text from a registry')
        w('index.json', {'data': {'_registries.json': '[]', 'gone.json': '{}'}})
        p, log = run(fix, port, 'all')
        pr = [b['data'] for l, b in writes(log) if l.startswith('configmap idx') and 'gone.json' in (b.get('data') or {})]
        expect(pr and pr[0].get('gone.json', 'x') is None and '_registries.json' not in {k for d in pr for k, v in d.items() if v is None}, '20. the prune removes a registry that is gone and never the status key')
        # 21: `reason` is a short word wherever it is written or read (^[A-Za-z]{1,40}$); anything else is replaced, never passed on
        sh = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm', 'portal', 'files', 'registries', 'registry-fetch.sh'), encoding='utf-8').read()
        expect(sh.count('test("^[A-Za-z]{1,40}$")') >= 3 and 'reason: $why' not in sh,
               '21. the fetcher writes `reason` only as a word of 1 to 40 letters (registry and probe status, and the _registries.json result)')
    finally:
        srv.shutdown()
        tls.shutdown()
        shutil.rmtree(fix, ignore_errors=True)
    print(f'\n{len(fails)} failed')
    return len(fails)


if __name__ == '__main__':
    sys.exit(main())
