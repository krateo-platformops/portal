#!/usr/bin/env python3
r"""
lint-no-outside-assets — no chart sets a picture, script or font address of an outside service as a default.

WHY. A picture, script or font address that a chart writes for the person is fetched by the BROWSER of whoever looks at the page: the outside
service sees that person's address and the moment they looked. A built-in user's avatarURL or a form's fallback picture is such a default.
The portal draws the person's initials from an empty address, so no default needs one.

WHAT IT CATCHES, in two passes over every chart under helm/:
  1. RENDERED (the chart's ci values, if any; helm/portal also with its sample-user flag on): any string value whose KEY names a picture, script
     or font (avatar, picture, image, img, logo, icon, favicon, src, font, script, stylesheet; URL, Url, Uri or Href beside it) and whose value is
     an absolute address (http://, https:// or //) to a host outside the cluster (a name without a dot, or ending .svc, .cluster.local, .local,
     or localhost, is inside).
  2. SOURCE (comments removed: `{{/* */}}` blocks and whole `#` lines): any address in a template that is on a known picture, script or font
     service, or whose path ends in an image, script, stylesheet or font file extension. That finds a default hidden in a jq expression
     (`... else "https://example.com/p.png" end`), which no key says anything about.
A link a person clicks (a documentation address, a repository, a status page) is not an asset: it matches neither pass.

    python3 scripts/lint-no-outside-assets.py        Exit code = findings. Needs helm.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

import yaml

import _chart_values

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = re.compile(r'(?i)^(avatar|picture|image|img|logo|icon|favicon|src|font|script|stylesheet|background(image)?)(url|uri|href)?$')
URL = re.compile(r'(?:https?:)?//[A-Za-z0-9][A-Za-z0-9.\-]*(?::\d+)?(?:/[^\s"\'`<>)\\]*)?')
ASSET_EXT = re.compile(r'(?i)\.(png|jpe?g|gif|svg|webp|ico|avif|bmp|js|mjs|css|woff2?|ttf|otf|eot)$')
SERVICES = ('gravatar.com', 'pravatar.cc', 'googleapis.com', 'gstatic.com', 'cdnjs.cloudflare.com', 'jsdelivr.net', 'unpkg.com', 'fontawesome.com',
            'bootstrapcdn.com', 'typekit.net', 'adobe.com/fonts', 'ui-avatars.com', 'robohash.org', 'dicebear.com', 'placehold.co', 'picsum.photos')
COMMENT_BLOCK = re.compile(r'\{\{-?\s*/\*.*?\*/\s*-?\}\}', re.S)


def outside(url):
    host = urllib.parse.urlparse(url if not url.startswith('//') else 'https:' + url).hostname or ''
    return '.' in host and not host.endswith(('.svc', '.cluster.local', '.local')) and host != 'localhost'


def rendered_findings(node, path=''):
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, str) and KEYS.match(str(k)) and re.match(r'(https?:)?//', v) and outside(v):
                out.append(f'{path}.{k} = {v}')
            out += rendered_findings(v, f'{path}.{k}')
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += rendered_findings(v, f'{path}[{i}]')
    return out


def source_findings(text):
    body = COMMENT_BLOCK.sub('', text)
    body = '\n'.join(l for l in body.splitlines() if not l.lstrip().startswith('#'))
    out = []
    for m in URL.finditer(body):
        u = m.group(0).rstrip('.,;')
        if not outside(u):
            continue
        p = urllib.parse.urlparse(u if not u.startswith('//') else 'https:' + u)
        if any(s in u for s in SERVICES) or ASSET_EXT.search(p.path or ''):
            out.append(u)
    return out


def render(chart_dir, sets=()):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(chart_dir, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        t = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(t.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        proc = subprocess.run(['helm', 'template', 'lint', staged, '--namespace', 'krateo-system'] + _chart_values.ci_values_args(staged) + [a for s in sets for a in ('--set', s)],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f'helm template {chart_dir} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


PLANTED = [
    ('rendered: a built-in user with a picture service address', 'r', {'spec': {'avatarURL': 'https://i.pravatar.cc/256?img=69'}}),
    ('rendered: a protocol-relative script', 'r', {'spec': {'widgetData': {'script': '//cdn.example.org/x.js'}}}),
    ('rendered: a logo on a list entry', 'r', {'items': [{'logoUrl': 'https://example.org/brand'}]}),
    ('source: a fallback picture inside a jq expression', 's', 'value: \'${ if .a then .a else "https://www.gravatar.com/avatar/?d=mp" end }\''),
    ('source: an image file on an unlisted host', 's', 'img: https://static.example.org/p/logo.png'),
    ('source: a font stylesheet', 's', '@import url(https://fonts.googleapis.com/css2?family=Inter);'),
]
CLEAN = [
    ('rendered: an empty avatar', 'r', {'spec': {'avatarURL': ''}}),
    ('rendered: an in-cluster picture', 'r', {'spec': {'image': 'http://assets.krateo-system.svc/logo.png'}}),
    ('rendered: a container image reference', 'r', {'spec': {'image': 'ghcr.io/krateoplatformops/x:1.0'}}),
    ('source: a documentation link', 's', 'href: https://docs.krateo.io/key-concepts/overview'),
    ('source: an address in a comment', 's', '{{/* was https://i.pravatar.cc/256?img=69 */}}\n# https://www.gravatar.com/avatar\nkind: X'),
    ('source: an in-cluster address', 's', 'path: http://snowplow.krateo-system.svc:8081/x.js'),
]


def check(kind, thing):
    return rendered_findings(thing) if kind == 'r' else source_findings(thing)


def self_test():
    bad = [f'self-test: planted {w!r} was not caught' for w, k, t in PLANTED if not check(k, t)]
    bad += [f'self-test: clean {w!r} was flagged: {check(k, t)}' for w, k, t in CLEAN if check(k, t)]
    print(f'lint-no-outside-assets self-test: {len(PLANTED)} planted, {len(CLEAN)} clean, {len(bad)} wrong')
    return bad


def main():
    violations = self_test()
    n = 0
    for meta in sorted(glob.glob(os.path.join(HERE, '..', 'helm', '*', 'Chart.yaml'))):
        d = os.path.dirname(meta)
        chart = os.path.basename(d)
        runs = [()] + ([('enableCyberjokerUser=true',)] if chart == 'portal' else [])
        for sets in runs:
            for doc in render(d, sets):
                n += 1
                for f in rendered_findings(doc.get('spec') or {}, 'spec'):
                    violations.append(f'{chart}: {doc.get("kind")} {(doc.get("metadata") or {}).get("name")}: {f}')
        for tpl in sorted(glob.glob(os.path.join(d, 'templates', '*'))):
            if os.path.isfile(tpl):
                for u in source_findings(open(tpl, encoding='utf-8').read()):
                    violations.append(f'{chart}: {os.path.basename(tpl)} names an outside picture, script or font address: {u}')
    for v in violations:
        print('  ' + v)
    print(f'lint-no-outside-assets: {n} rendered documents, {len(violations)} violation(s)')
    return len(violations)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
