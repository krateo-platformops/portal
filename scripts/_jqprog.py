"""jq's argv for a program that may be long.

A chart's RESTAction filter is one string, and Linux refuses a single argument over 128 KB (MAX_ARG_STRLEN,
`OSError: [Errno 7] Argument list too long`): the blueprint-detail filter is past it. The program is therefore
written to a file and handed to jq with `-f`, which reads it whole; a program file takes `#` comments the same
way a literal block does. Files are removed at exit.
"""
import atexit
import os
import tempfile

_files = []


def _cleanup():
    for p in _files:
        try:
            os.unlink(p)
        except OSError:
            pass


atexit.register(_cleanup)


def argv(jq, program, *options):
    """[jq, '-c', *options, '-f', FILE] for `program`; `options` come before -f (e.g. '-L', dir)."""
    fd, path = tempfile.mkstemp(suffix='.jq')
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        fh.write(program)
    _files.append(path)
    return [jq, '-c', *options, '-f', path]
