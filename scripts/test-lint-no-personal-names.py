#!/usr/bin/env python3
"""The control of lint-no-personal-names: a clean tree passes, and each planted spelling fails with file:line and
without echoing the token. This file never holds the names: each is rebuilt at runtime from two parts that are not
the names on their own, and checked against the hash list.

Planted: a bare word; camelCase; hyphenated; dotted; upper case; inside a longer run; in a file NAME; in a binary
(skipped). Clean: ordinary prose, and a word that merely shares letters. Also the negative control against the
last tree that carried the names (the commit named in NEGATIVE_CONTROL_REV, when the repository has it).
Usage: test-lint-no-personal-names.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import hashlib
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
LINT = os.path.join(HERE, 'lint-no-personal-names.py')
sys.path.insert(0, HERE)
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location('lint_names', LINT)
lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint)

# Parts of the two listed names, split so that neither part is a name; joined at runtime.
FIRST = ('di', 'ego')
SECOND = ('br', 'aga')
# The last main commit before the names were removed; the negative control reads it when the repository has it.
NEGATIVE_CONTROL_REV = '2f17760'


def name(parts):
    token = ''.join(parts)
    assert hashlib.sha256(token.encode()).hexdigest() in lint.HASHES, 'fixture token is not on the list'
    return token


def run(tree):
    proc = subprocess.run([sys.executable, LINT, tree], capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout + proc.stderr


def tree_with(tmp, files):
    root = os.path.join(tmp, f'tree{len(os.listdir(tmp))}')
    os.makedirs(root)
    for rel, content in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(content if isinstance(content, bytes) else content.encode())
    return root


def main():
    failed = []

    def expect(label, got, want):
        if got != want:
            failed.append(label)
            print(f'FAIL {label}: got {got!r}, want {want!r}')
        else:
            print(f'ok   {label}')

    a, b = name(FIRST), name(SECOND)
    with tempfile.TemporaryDirectory() as tmp:
        clean = tree_with(tmp, {'a.yaml': 'text: nothing personal here\n', 'b/c.py': '# decided 2026-11-14, Q4 (a)\n',
                                'd.txt': 'dieg o and bra ga are not the names\n'})
        code, out = run(clean)
        expect('clean tree passes', code, 0)

        spellings = {
            'bare word': f'# decided by {a}\n',
            'camelCase': f'x = "{a.capitalize()}{b.capitalize()}"\n',
            'hyphenated': f'user: {a}-{b}\n',
            'dotted, with a domain': f'mail: {a}.{b}@example.com\n',
            'upper case': f'{a.upper()}\n',
            'inside a longer run': f'{a}{b}ish\n',
            'snake_case': f'{b}_user\n',
        }
        for label, line in spellings.items():
            root = tree_with(tmp, {'ok.txt': 'fine\n', 'f.txt': 'fine\n' + line})
            code, out = run(root)
            expect(f'{label}: fails', code, 1)
            expect(f'{label}: reported at file:line', 'f.txt:2:' in out, True)
            expect(f'{label}: the token is not echoed', a in out.lower() or b in out.lower(), False)

        root = tree_with(tmp, {f'docs/{a}-notes.md': 'fine\n'})
        code, out = run(root)
        expect('a file name is checked', (code, 'the file name' in out), (1, True))
        expect('the file name is not echoed', a in out.lower(), False)

        root = tree_with(tmp, {'blob.bin': b'\0\1\2' + a.encode()})
        expect('a binary file is skipped', run(root)[0], 0)

    # Negative control: the lint fails on the last tree that carried the names.
    probe = subprocess.run(['git', '-C', REPO, 'cat-file', '-e', f'{NEGATIVE_CONTROL_REV}^{{commit}}'], capture_output=True, check=False)
    if probe.returncode == 0:
        with tempfile.TemporaryDirectory() as tmp:
            archive = subprocess.run(['git', '-C', REPO, 'archive', NEGATIVE_CONTROL_REV], capture_output=True, check=True).stdout
            subprocess.run(['tar', '-x', '-C', tmp], input=archive, check=True)
            code, out = run(tmp)
            expect('negative control: the lint fails on the tree before the scrub', code > 0, True)
            print('     ' + out.strip().splitlines()[-1])
    else:
        print(f'skip negative control: {NEGATIVE_CONTROL_REV} is not in this clone (a shallow checkout)')

    code, out = run(REPO)
    expect('this repository is clean', (code, out.strip().splitlines()[-1]), (0, 'lint-no-personal-names: clean'))
    print(f'\n{len(failed)} failed' if failed else '\nall passed')
    return len(failed)


if __name__ == '__main__':
    sys.exit(main())
