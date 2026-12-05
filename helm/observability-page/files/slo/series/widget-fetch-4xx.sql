SELECT toDateTime(toStartOfInterval(TimeUnix, INTERVAL {step:UInt32} SECOND)) AS ts,
       Attributes['http.response.status_code'] AS status_code,
       sum(Value) AS widget_fetch_4xx
FROM otel_metrics_sum
WHERE MetricName = 'traces.span.metrics.calls'
  AND ServiceName = 'krateo-frontend'
  AND Attributes['span.name'] = 'krateo.widget.fetch'
  AND match(Attributes['http.response.status_code'], '^4[0-9][0-9]$')
  AND TimeUnix >= {start:DateTime64(9)} AND TimeUnix < {end:DateTime64(9)}
GROUP BY ts, status_code
ORDER BY ts, status_code
