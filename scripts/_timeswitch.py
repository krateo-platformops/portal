"""The browser's time switches, for the tests that read what a person sees (a port of frontend ui/src/utils/timeSwitch.ts,
release 1.8.176; the frontend's own tests are the specification).

A RESTAction sends instants and the browser decides, from its clock and its zone, so a test that reads a widget's output
must do the same at a FIXED time. `resolve_text(text, now, tz)` and `resolve_tree(tree, now, tz)` write, for `now` (an aware
datetime) in the zone `tz` (an IANA name; the viewer's own in a browser):

  {until:<ISO>|text}     the text while now is before the time           {from:<ISO>|text}   from the time on
  {count:today:<ISO>,..} how many of the times fall on the viewer's day
  showFrom / showUntil   on an object in an array: it is there from / until that time

Anything it cannot read stays as written, as in the browser. It models what the portal's charts use, nothing more:
`\\{`, `\\}` and `\\\\` escape inside a switch's text.
"""
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ISO = re.compile(r'\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]+(?:Z|[+-]\d{2}:?\d{2})?)?')
COUNT = re.compile(r'\{count:today:([^{}]*)\}')
DATE_ONLY = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def instant(value):
    """An aware datetime for an ISO string, or None (a date alone is midnight UTC, as Date.parse reads it)."""
    if not isinstance(value, str) or not ISO.fullmatch(value.strip()):
        return None
    text = value.strip().replace(' ', 'T')
    if DATE_ONLY.match(text):
        text += 'T00:00:00Z'
    text = text.replace('Z', '+00:00')
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _count_today(lst, now, tz):
    zone = ZoneInfo(tz)
    today = now.astimezone(zone).date().isoformat()
    n = 0
    for piece in (p.strip() for p in lst.split(',')):
        at = instant(piece) if piece else None
        if at is None:
            continue
        if (piece if DATE_ONLY.match(piece) else at.astimezone(zone).date().isoformat()) == today:
            n += 1
    return n


def _switch(text, start):
    m = re.compile(r'\{(until|from):').match(text, start)
    if not m:
        return None
    iso = ISO.match(text, m.end())
    if not iso or text[iso.end():iso.end() + 1] != '|':
        return None
    at = instant(iso.group(0))
    if at is None:
        return None
    body_start, depth, i = iso.end() + 1, 1, iso.end() + 1
    while i < len(text):
        c = text[i]
        if c == '\\':
            i += 1
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return m.group(1), at, text[body_start:i], i + 1
        i += 1
    return None


def resolve_text(text, now, tz='UTC', inside=False):
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == '\\' and i + 1 < len(text) and text[i + 1] in '{}\\':
            out.append(text[i + 1] if inside else text[i:i + 2])
            i += 2
        elif c == '{':
            found = _switch(text, i)
            if found:
                kind, at, body, end = found
                if (now < at) if kind == 'until' else (now >= at):
                    out.append(resolve_text(body, now, tz, True))
                i = end
                continue
            m = COUNT.match(text, i)
            if m:
                out.append(str(_count_today(m.group(1), now, tz)))
                i = m.end()
                continue
            out.append(c)
            i += 1
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def _shown(entry, now):
    start, end = instant(entry.get('showFrom')), instant(entry.get('showUntil'))
    return (start is None or now >= start) and (end is None or now < end)


def resolve_tree(tree, now, tz='UTC'):
    if isinstance(tree, str):
        return resolve_text(tree, now, tz) if '{' in tree else tree
    if isinstance(tree, list):
        return [resolve_tree(x, now, tz) for x in tree
                if not (isinstance(x, dict) and ('showFrom' in x or 'showUntil' in x) and not _shown(x, now))]
    if isinstance(tree, dict):
        return {k: resolve_tree(v, now, tz) for k, v in tree.items()}
    return tree
