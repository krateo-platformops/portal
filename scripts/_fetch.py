"""
_fetch — the one way a check downloads a file.

WHAT HAPPENED. A check of the merge queue failed once because one download answered "Connection reset by peer", and the
pull request had to be queued again. None of the checks that download a file tried a second time.

WHAT IT DOES. fetch(url) returns the bytes of the answer. A network error (a reset, a timeout, a name that does not
resolve, a half answer) and an HTTP 429 or 5xx are tried again after a growing pause, PAUSES seconds each, so four
attempts in all. Any other HTTP answer (404, 403, 401 ...) is not a blip: it fails at once, after exactly one request,
and the message says the answer was not retried. After the last attempt the call raises FetchError naming the address,
the number of attempts and the last error: a check that cannot read what it needs FAILS, it is never skipped.
It retries only the transport. What the caller does with the bytes (a checksum, a parse) is not retried: a wrong
checksum is a finding, not a blip.

fetch() takes a url or a urllib.request.Request, and the timeout in seconds. Usage of the module itself: none; its
controls are scripts/test-fetch.py.
"""
import urllib.error
import urllib.request
import time

PAUSES = (2, 4, 8)          # seconds before attempts 2, 3 and 4
_sleep = time.sleep


class FetchError(OSError):
    """The download failed for good; str() names the address and the last error. An OSError, as the
    urllib errors it replaces are, so a caller that already catches those still catches it."""


def _address(target):
    return target.full_url if isinstance(target, urllib.request.Request) else target


def retryable(exc):
    """True for what a second try can fix: a network error, a 429, a 5xx."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, (urllib.error.URLError, OSError, EOFError)) or type(exc).__name__ in (
        'IncompleteRead', 'RemoteDisconnected', 'BadStatusLine', 'HTTPException')


def fetch(target, timeout=30):
    url = _address(target)
    attempts = len(PAUSES) + 1
    last = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(target, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:                                  # noqa: BLE001 - classified just below
            if not retryable(exc):
                raise FetchError(f'{url}: {type(exc).__name__}: {exc} (not a network blip, so not retried)') from exc
            last = f'{type(exc).__name__}: {exc}'
            if attempt < attempts - 1:
                _sleep(PAUSES[attempt])
    raise FetchError(f'{url}: gave up after {attempts} attempts, the last error was {last}')
