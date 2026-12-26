#!/usr/bin/env python3
"""The Alerts list's card footer for a PENDING alert: "Pending since <time>" when the record knows it (status.stateSince, the field a firing alert uses),
and no line when it does not (as before). It has its own catalog message (app.alerts.cards.foot-pending): app.alerts.cards.foot has no pending branch and a
published text keeps its meaning. Firing and OK footers are untouched (test-alerts-list-keys.py). Runs the chart's own jq. JQ=<gojq> runs it on snowplow's engine."""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
CH = tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'alerts-page')))


def alert(name, state, **status):
    return {'metadata': {'name': name, 'namespace': 'team-a', 'labels': {}, 'annotations': {}},
            'spec': {'displayName': name, 'description': 'd', 'threshold': 1, 'thresholdType': 'above', 'interval': '5m'},
            'status': {'state': state, 'type': 'Logs', 'hyperdxAlertId': 'h-' + name, **status}}


def rows(*alerts):
    out = tbi.resolve(CH, 'obs-alerts', {'alerts': {'items': list(alerts)}, 'incidents': {'items': []}, 'listAll': {'allowed': True},
                                        'readNamespaces': {'items': [{'metadata': {'name': 'team-a'}}]}}, {'status': 'all'})
    return {r['routeName']: r for r in out['rows']}


def main():
    f = []
    r = rows(alert('known', 'PENDING', stateSince='2026-12-24T09:30:00+00:00'), alert('unknown', 'PENDING'), alert('empty', 'PENDING', stateSince=''),
             alert('bad', 'PENDING', stateSince='yesterday'), alert('firing', 'ALERT', stateSince='2026-12-24T09:30:00Z'), alert('ok', 'OK', okSince='2026-12-23T04:00:00Z'))
    k = r['known']
    if (k['detailKey'], k['detailParams']['since']) != ('app.alerts.cards.foot-pending', '{moment:2026-12-24T09:30:00Z}'):
        f.append(f'a pending alert with a known time: {k["detailKey"]}, {k["detailParams"]}')
    if k['detail'] != 'Pending since {moment:2026-12-24T09:30:00Z}':
        f.append(f'its English literal: {k["detail"]!r}')
    for n in ('unknown', 'empty', 'bad'):
        if r[n]['detail'] != '' or r[n]['detailKey'] != 'app.alerts.cards.foot':
            f.append(f'{n}: a pending alert whose time is not known keeps no line, as before: {r[n]["detail"]!r}, {r[n]["detailKey"]}')
    if (r['firing']['detailKey'], r['firing']['detailParams']['since_kind']) != ('app.alerts.cards.foot', 'alert') or (r['ok']['detailKey'], r['ok']['detailParams']['since_kind']) != ('app.alerts.cards.foot', 'ok'):
        f.append('firing and OK footers changed')
    for line in dict.fromkeys(f):
        print(f'FAIL  {line}')
    print(f'{"FAILED" if f else "ok"}: pending footer ({len(f)} failure(s))')
    return 1 if f else 0


if __name__ == '__main__':
    sys.exit(main())
