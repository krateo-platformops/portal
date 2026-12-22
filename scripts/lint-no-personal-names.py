#!/usr/bin/env python3
"""
lint-no-personal-names — no tracked file names a person or a customer on the owner's list.

This repository is public, and people's names do not belong in it: not in a comment that records who decided
something (write the date and the decision reference instead), not as a fixture identity (use a neutral one such as
"jordan.lee"). Git history is not rewritten; the current files are.

HOW. Each tracked text file is read line by line. A line is cut into runs of letters and digits (`first-last`,
`first_last`, `user@host` all split), each run is lowercased, and every window of the listed lengths inside it is
hashed with sha256 and looked up in HASHES. So `FirstLast`, `first.last`, `FIRST-LAST` and `firstlast` all match,
while this file holds only hashes and never the names themselves. A match is reported as file:line, never echoed.

THE LIST. HASHES maps sha256(lowercase token) to the token's length. To add a name:
python3 -c "import hashlib,sys; print(hashlib.sha256(sys.argv[1].lower().encode()).hexdigest(), len(sys.argv[1]))" <name>
and add the pair. Do not write the name anywhere in the commit.

Usage: lint-no-personal-names.py [root]   (root: a git work tree, or any directory; default the repository).
Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1)
import hashlib
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# sha256 of the lowercase token -> its length.
HASHES = {
    '00e48a815525529ba9d33f8761a167588fe00c47bc82f515cf791c482ed99ecc': 5,
    'ef376b8f315b030ebdbe2a586de3d11052faa92b8a9c58c72c98324b2a54a6c6': 5,
    'eea2b4be577127834ce30c5fecbee21878354f59d7d7713f2059945c127c6133': 8,
}
LENGTHS = sorted(set(HASHES.values()))
RUN = re.compile(r'[A-Za-z0-9]+')


def tracked(root):
    """The files to read: `git ls-files` in a work tree, otherwise every file under root."""
    if os.path.exists(os.path.join(root, '.git')):
        out = subprocess.run(['git', '-C', root, 'ls-files', '-z'], capture_output=True, check=True).stdout
        return [p for p in out.decode('utf-8', 'surrogateescape').split('\0') if p]
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != '.git']
        found += [os.path.relpath(os.path.join(base, f), root) for f in files]
    return found


def line_hits(text, hashes=HASHES):
    """True if any run of letters and digits in text holds a listed token (as a whole or inside a longer run)."""
    lengths = sorted(set(hashes.values()))
    for run in RUN.findall(text):
        run = run.lower()
        for n in lengths:
            for i in range(len(run) - n + 1):
                if hashlib.sha256(run[i:i + n].encode()).hexdigest() in hashes:
                    return True
    return False


def masked(text, hashes=HASHES):
    """text with every listed token replaced by ***, so a file name can be reported without echoing it."""
    out = []
    for piece in re.split(r'([A-Za-z0-9]+)', text):
        low = piece.lower()
        hit = [(i, n) for n in sorted(set(hashes.values())) for i in range(len(low) - n + 1)
               if hashlib.sha256(low[i:i + n].encode()).hexdigest() in hashes]
        for i, n in sorted(hit, reverse=True):
            piece = piece[:i] + '*' * n + piece[i + n:]
        out.append(piece)
    return ''.join(out)


def scan(root):
    """[(path, line number)] of every hit; the path itself is checked as line 0."""
    hits = []
    for rel in tracked(root):
        if line_hits(rel):
            hits.append((rel, 0))
        full = os.path.join(root, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        with open(full, 'rb') as fh:
            data = fh.read()
        if b'\0' in data:
            continue   # binary
        for number, line in enumerate(data.decode('utf-8', 'replace').splitlines(), 1):
            if line_hits(line):
                hits.append((rel, number))
    return hits


def main():
    args = [a for a in sys.argv[1:]]
    root = os.path.abspath(args[0]) if args else REPO
    hits = scan(root)
    for rel, number in hits:
        where = f'{rel}:{number}' if number else f'{masked(rel)} (the file name)'
        print(f'{where}: names a person; write the date and the decision reference instead, or a neutral identity')
    if hits:
        print(f'\nlint-no-personal-names: {len(hits)} finding(s) in {len({h[0] for h in hits})} file(s)')
    else:
        print('lint-no-personal-names: clean')
    return len(hits)


if __name__ == '__main__':
    sys.exit(min(main(), 255))
