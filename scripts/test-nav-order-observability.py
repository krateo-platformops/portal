#!/usr/bin/env python3
"""The sidebar's Observability group lists Agents before Platform review (the approved shell canvas, board 1).

Reads the two page roots as the chart ships them: the order is each root's `krateo.io/nav-order` annotation.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import re
import sys

ORDERS = {}
for name, path in (('agents', 'helm/portal-agents/templates/flex.page-agents.yaml'), ('reviews', 'helm/reviews-page/templates/flex.page-reviews.yaml'), ('audit', 'helm/audit-page/templates/flex.page-audit.yaml')):
    m = re.search(r'"krateo\.io/nav-order": "(\d+)"', open(path).read())
    ORDERS[name] = int(m.group(1)) if m else None

fail = 0
for label, ok in (('Agents is listed before Platform review', ORDERS['agents'] is not None and ORDERS['reviews'] is not None and ORDERS['agents'] < ORDERS['reviews']),
                  ('Platform review stays before Audit', ORDERS['reviews'] is not None and ORDERS['audit'] is not None and ORDERS['reviews'] < ORDERS['audit'])):
    if not ok:
        fail += 1
        print('FAIL ', label, ORDERS)
print(f'{"FAILED" if fail else "ok"}: nav order of the Observability group ({fail} failure(s))')
sys.exit(1 if fail else 0)
