#!/usr/bin/env python3
"""
lint-yaml-duplicate-keys — no mapping in a chart's Chart.yaml or values.yaml names the same key twice.

WHAT HAPPENED. Two changes each added `krateo.io/requires-snowplow`, `krateo.io/requires-snowplow-crd` and its
`-reason` to the annotations of helm/settings-page/Chart.yaml, in two places of the file, and both merged. YAML keeps
the LAST of two equal keys and says nothing, and so do Helm and every reader of the file here: the first reason was
lost, and had the two floors differed, the lower one would have won or lost by its position in the file. A floor is
what the installer refuses a pin by, so which line wins must never be an accident.

WHAT THIS CHECKS: every helm/*/Chart.yaml and helm/*/values.yaml (and a subchart's, at any depth under charts/)
parses, and no mapping in it, at any depth, holds two equal keys. Templates are not read: they are not YAML until
rendered. A finding names the file, the key and the lines of each occurrence.

Runs its own controls first: a duplicate at the top level, a duplicate in a nested mapping and a duplicate inside a
list item are each found; the same key in two DIFFERENT mappings is not one. Usage: lint-yaml-duplicate-keys.py [root].
Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1)
import glob
import os
import sys

import yaml


def duplicates(text):
    """[(key, [line, ...])] for every mapping of the document that holds a key more than once."""
    found = []

    def walk(node):
        if isinstance(node, yaml.MappingNode):
            seen = {}
            for key, value in node.value:
                if isinstance(key, yaml.ScalarNode):
                    seen.setdefault((key.tag, key.value), []).append(key.start_mark.line + 1)
                walk(key)
                walk(value)
            found.extend((k[1], lines) for k, lines in seen.items() if len(lines) > 1)
        elif isinstance(node, yaml.SequenceNode):
            for item in node.value:
                walk(item)

    for document in yaml.compose_all(text, Loader=yaml.SafeLoader):
        if document is not None:
            walk(document)
    return found


def controls():
    cases = [
        ('a duplicate at the top level', 'a: 1\nb: 2\na: 3\n', [('a', [1, 3])]),
        ('a duplicate in a nested mapping', 'annotations:\n  x: "1"\n  y: "2"\n  x: "1"\n', [('x', [2, 4])]),
        ('a duplicate inside a list item', 'items:\n  - name: a\n    name: b\n', [('name', [2, 3])]),
        ('the same key in two different mappings is not one', 'a:\n  name: x\nb:\n  name: y\nc:\n  - name: 1\n  - name: 2\n', []),
        ('a quoted and a plain spelling of one key are the same key', '"a": 1\na: 2\n', [('a', [1, 2])]),
    ]
    bad = [f'control "{name}": got {duplicates(text)}, want {want}' for name, text, want in cases if duplicates(text) != want]
    for line in bad:
        print('CONTROL FAILED', line)
    return len(bad)


def main(root):
    if controls():
        return 1
    files = sorted(set(glob.glob(os.path.join(root, 'helm', '**', 'Chart.yaml'), recursive=True)
                       + glob.glob(os.path.join(root, 'helm', '**', 'values.yaml'), recursive=True)))
    findings = 0
    for path in files:
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
        try:
            found = duplicates(text)
        except yaml.YAMLError as error:
            print(f'{os.path.relpath(path, root)}: does not parse: {error}')
            findings += 1
            continue
        for key, lines in found:
            print(f'{os.path.relpath(path, root)}: `{key}` is written {len(lines)} times in one mapping (lines {", ".join(map(str, lines))}); YAML keeps the last and drops the others')
            findings += 1
    print(f'lint-yaml-duplicate-keys: {len(files)} file(s), {findings} finding(s)')
    return findings


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')))
